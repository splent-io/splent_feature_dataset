"""Handing a dataset lineage over to another account (DL-8): TransferService.

Ownership never moves without the receiving account saying yes. A dataset
carries a permanent DOI and shows up in its owner's public listings, so
pushing one onto somebody unannounced would let any key holder plant a
record under a name that cannot refuse it. The offer waits
(DatasetTransferRequest) until the recipient accepts or declines, or the
sender cancels, and the lineage moves as a unit. API v1 is the way in
(routes_api.py); it leaves this feature with dataset_transfer (DL-17).
"""

import logging
from datetime import datetime
from typing import List, Optional

import pytz

from splent_framework.db import db

from splent_io.splent_feature_dataset.authors import clean_text
from splent_io.splent_feature_dataset.errors import DatasetOwnershipError
from splent_io.splent_feature_dataset.fair_metadata import site_publisher
from splent_io.splent_feature_dataset.models import (
    DataSet,
    DatasetTransferRequest,
    DatasetTransferStatus,
)
from splent_io.splent_feature_dataset.repositories import (
    DataSetRepository,
    DatasetTransferRequestRepository,
)
from splent_io.splent_feature_dataset.stacked import optional, storage

logger = logging.getLogger(__name__)


def _now():
    return datetime.now(pytz.utc)


class TransferService:
    """The offers of a lineage to another account (see the module doc)."""

    def __init__(self):
        self.repository = DatasetTransferRequestRepository()
        self.datasets = DataSetRepository()
        self.session = db.session

    def request(
        self, dataset: DataSet, current_owner, new_owner, message: Optional[str] = None
    ) -> DatasetTransferRequest:
        """Offer a dataset lineage to another account, pending their answer.

        Nothing moves here. The offer is created, the recipient is told, and
        ownership moves only when they accept.
        """
        lineage = dataset.all_versions()
        self._assert_transferable(dataset, lineage, current_owner, new_owner)

        blocking = self.repository.get_pending_for_datasets(
            [version.id for version in lineage]
        )
        if blocking:
            raise DatasetOwnershipError(
                f"A transfer of this dataset is already pending (transfer {blocking[0].id}). "
                "Cancel it before opening another one."
            )

        transfer = self.repository.create(
            dataset_id=dataset.id,
            from_user_id=current_owner.id,
            to_user_id=new_owner.id,
            status=DatasetTransferStatus.PENDING,
            message=clean_text(message)[:500] if message else None,
        )
        logger.info(
            "[TRANSFER] Offer %s created for lineage %s from user %s to user %s",
            transfer.id,
            [version.id for version in lineage],
            current_owner.id,
            new_owner.id,
        )
        self._notify_offer(transfer, dataset, current_owner, new_owner)
        return transfer

    def accept(self, transfer: DatasetTransferRequest, recipient) -> List[DataSet]:
        """Accept a pending offer and move the whole lineage."""
        if not transfer.is_pending():
            raise DatasetOwnershipError(
                f"This transfer is already {transfer.status.value}."
            )
        if transfer.to_user_id != recipient.id:
            raise DatasetOwnershipError(
                "Only the account the dataset was offered to can accept it."
            )
        dataset = self.datasets.get_by_id(transfer.dataset_id)
        if dataset is None:
            raise DatasetOwnershipError("The dataset offered no longer exists.")
        sender = dataset.user
        if dataset.user_id != transfer.from_user_id:
            raise DatasetOwnershipError(
                "The dataset changed owner after the offer was made."
            )

        lineage = self.move(dataset, recipient)
        transfer.status = DatasetTransferStatus.ACCEPTED
        transfer.resolved_at = _now()
        self.session.commit()
        self._notify_resolution(transfer, dataset, sender, recipient, "accepted")
        return lineage

    def decline(
        self, transfer: DatasetTransferRequest, recipient
    ) -> DatasetTransferRequest:
        """Refuse a pending offer. Nothing changes owner."""
        if not transfer.is_pending():
            raise DatasetOwnershipError(
                f"This transfer is already {transfer.status.value}."
            )
        if transfer.to_user_id != recipient.id:
            raise DatasetOwnershipError(
                "Only the account the dataset was offered to can decline it."
            )
        transfer.status = DatasetTransferStatus.DECLINED
        transfer.resolved_at = _now()
        self.session.commit()
        dataset = self.datasets.get_by_id(transfer.dataset_id)
        self._notify_resolution(
            transfer, dataset, transfer.from_user, recipient, "declined"
        )
        return transfer

    def cancel(
        self, transfer: DatasetTransferRequest, sender
    ) -> DatasetTransferRequest:
        """Withdraw an offer that has not been answered yet."""
        if not transfer.is_pending():
            raise DatasetOwnershipError(
                f"This transfer is already {transfer.status.value}."
            )
        if transfer.from_user_id != sender.id:
            raise DatasetOwnershipError(
                "Only the account that offered the dataset can cancel the transfer."
            )
        transfer.status = DatasetTransferStatus.CANCELLED
        transfer.resolved_at = _now()
        self.session.commit()
        return transfer

    def get(self, transfer_id: int) -> Optional[DatasetTransferRequest]:
        return self.repository.get_by_id(transfer_id)

    def involving(self, user_id: int, status: Optional[str] = None):
        parsed_status = None
        if status:
            try:
                parsed_status = DatasetTransferStatus(status)
            except ValueError:
                raise DatasetOwnershipError(
                    "Unknown transfer status. Use one of: "
                    + ", ".join(member.value for member in DatasetTransferStatus)
                )
        return self.repository.get_involving_user(user_id, parsed_status)

    def move(self, dataset: DataSet, new_owner) -> List[DataSet]:
        """Move a dataset and its whole version lineage to another account.

        The lineage moves as a unit on purpose. Versioning requires owning the
        node being versioned, so moving a single node would scatter one
        logical record across two accounts and leave the rest of the chain
        unversionable by either of them.

        A file is kept by a key that does not name its owner (hubfile's
        storage), so the move is the UPDATE of the owner. A file still in
        the folder of its old owner (the layout of hubfile 0.4) goes to its
        key first, in the same transaction.

        Returns the moved lineage, oldest first.
        """
        lineage = dataset.all_versions()
        previous_owner = dataset.user
        previous_owner_id = dataset.user_id
        self._assert_transferable(dataset, lineage, previous_owner, new_owner)

        files = storage()
        try:
            for version in lineage:
                if files is not None:
                    files.settle_dataset(version)
                version.user_id = new_owner.id
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

        logger.info(
            "[TRANSFER] Lineage %s moved from user %s to user %s",
            [version.id for version in lineage],
            previous_owner_id,
            new_owner.id,
        )
        return lineage

    @staticmethod
    def _assert_transferable(dataset, lineage, current_owner, new_owner) -> None:
        if new_owner.id == current_owner.id:
            raise DatasetOwnershipError("The dataset already belongs to that account.")
        if not any(version.id == dataset.id for version in lineage):
            # all_versions walks the whole tree from the root, so this cannot
            # happen; if it ever did, moving a lineage the dataset is not part
            # of would move the wrong rows and report success.
            raise DatasetOwnershipError(
                "The dataset is not part of the lineage it resolves to."
            )
        foreign = [
            version.id for version in lineage if version.user_id != current_owner.id
        ]
        if foreign:
            raise DatasetOwnershipError(
                f"This version lineage is split across several accounts (datasets {foreign}) "
                "and cannot be transferred automatically."
            )

    def _notify_offer(self, transfer, dataset, sender, recipient) -> None:
        """Tell the recipient a dataset is waiting for their answer.

        Best effort. A mail outage must not block the offer, which is visible
        through the transfers endpoint either way.
        """
        site = site_publisher().name
        body = (
            f"Account {sender.id} on {site} wants to transfer the dataset "
            f'"{dataset.ds_meta_data.title}" (dataset {dataset.id}) and all of its versions to you.\n\n'
            f"Nothing has changed yet. Accept or decline transfer {transfer.id} "
            f"through the API of {site} to answer."
        )
        self._send(recipient, f"A dataset on {site} has been offered to you", body)

    def _notify_resolution(self, transfer, dataset, sender, recipient, outcome) -> None:
        if sender is None:
            return
        title = (
            dataset.ds_meta_data.title
            if dataset is not None
            else f"dataset {transfer.dataset_id}"
        )
        body = f'Account {recipient.id} {outcome} the transfer of "{title}" (transfer {transfer.id}).'
        self._send(
            sender,
            f"Your dataset transfer on {site_publisher().name} was {outcome}",
            body,
        )

    @staticmethod
    def _send(user, subject: str, body: str) -> None:
        address = getattr(user, "email", None)
        if not address:
            return
        try:
            mail = optional("MailService")
            if mail is None:
                return
            mail.send(address, subject, body)
        except Exception as exc:  # noqa: BLE001 - notification is not part of the transaction
            logger.warning("[TRANSFER] Could not notify %s: %s", address, exc)
