// The top datasets section of the home page (hooks/home_datasets.html)
// draws skeleton cards and keeps the real ones hidden until the page has
// loaded, then swaps them. On a page without that section it does nothing.
document.addEventListener('DOMContentLoaded', function () {
    const real = document.getElementById('main-datasets-real');
    const skeleton = document.getElementById('main-datasets-skeleton');
    if (real) real.classList.remove('d-none');
    if (skeleton) skeleton.remove();
});
