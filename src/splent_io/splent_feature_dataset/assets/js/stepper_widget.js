// The steps of the upload and edit forms, drawn with Bootstrap's classes and
// driven by no script of the shell.
//
// The markup is a root element holding, in order,
//   [data-stepper-element="nav"]      the list entry of each step,
//   [data-stepper-element="content"]  the panel of each step,
// and the buttons [data-stepper-action="previous" | "next" | "submit"].
// Steps count from 1, in document order. A step whose nav entry carries
// data-stepper-skip is passed over by goNext() and goPrevious(): the edit
// form keeps the upload step in the page and never shows it.
//
// The buttons move nothing by themselves. A click on Back or Continue sends
// "previous" or "next" with the stepper, and the form decides whether to
// call goPrevious() or goNext(), as it validates first. "changed" follows
// every move, once the page shows the new step.
//
// On each move the root gets first, between or last, the nav entries
// current, completed or pending (the current one aria-current="step"), the
// current panel loses d-none and the others get it, Back hides on the first
// step, and Continue gives way to Submit on the last.

const instances = new WeakMap();

export class Stepper {
    constructor(root) {
        this.root = root;
        this.navs = Array.from(root.querySelectorAll('[data-stepper-element="nav"]'));
        this.panels = Array.from(root.querySelectorAll('[data-stepper-element="content"]'));
        this.buttons = {
            previous: root.querySelector('[data-stepper-action="previous"]'),
            next: root.querySelector('[data-stepper-action="next"]'),
            submit: root.querySelector('[data-stepper-action="submit"]'),
        };
        this.handlers = { next: [], previous: [], changed: [] };
        this.current = 1;
        this.previous = null;

        ['previous', 'next'].forEach((action) => {
            const button = this.buttons[action];
            if (!button) return;
            button.addEventListener('click', (event) => {
                event.preventDefault();
                this.trigger(action);
            });
        });

        instances.set(root, this);
        this.refresh();
    }

    static getInstance(root) {
        return instances.get(root) || null;
    }

    get totalSteps() {
        return this.navs.length;
    }

    on(name, handler) {
        this.handlers[name].push(handler);
        return this;
    }

    off(name, handler) {
        this.handlers[name] = this.handlers[name].filter((known) => known !== handler);
        return this;
    }

    trigger(name) {
        this.handlers[name].forEach((handler) => handler(this));
    }

    getCurrentStepIndex() {
        return this.current;
    }

    // The step the last move came from, null before the first move.
    getPreviousStepIndex() {
        return this.previous;
    }

    isSkipped(index) {
        const nav = this.navs[index - 1];
        return Boolean(nav && nav.hasAttribute('data-stepper-skip'));
    }

    goTo(index) {
        if (index < 1 || index > this.totalSteps || index === this.current) return this;
        this.previous = this.current;
        this.current = index;
        this.refresh();
        this.trigger('changed');
        return this;
    }

    goNext() {
        let index = this.current + 1;
        while (index <= this.totalSteps && this.isSkipped(index)) index += 1;
        return index <= this.totalSteps ? this.goTo(index) : this;
    }

    goPrevious() {
        let index = this.current - 1;
        while (index >= 1 && this.isSkipped(index)) index -= 1;
        return index >= 1 ? this.goTo(index) : this;
    }

    refresh() {
        const first = this.current === 1;
        const last = this.current === this.totalSteps;
        this.root.classList.toggle('first', first);
        this.root.classList.toggle('last', last);
        this.root.classList.toggle('between', !first && !last);

        this.navs.forEach((nav, position) => {
            const index = position + 1;
            nav.classList.toggle('current', index === this.current);
            nav.classList.toggle('completed', index < this.current);
            nav.classList.toggle('pending', index > this.current);
            if (index === this.current) {
                nav.setAttribute('aria-current', 'step');
            } else {
                nav.removeAttribute('aria-current');
            }
        });
        this.panels.forEach((panel, position) => {
            const current = position + 1 === this.current;
            panel.classList.toggle('current', current);
            panel.classList.toggle('d-none', !current);
        });

        const { previous, next, submit } = this.buttons;
        if (previous) previous.classList.toggle('d-none', first);
        if (next) next.classList.toggle('d-none', last);
        if (submit) submit.classList.toggle('d-none', !last);
    }
}
