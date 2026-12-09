// Live, typo-tolerant search for the Lost / Found boards.
// Expects a form with data-live-search="<api url>" and data-item-type="lost|found",
// plus #searchResults, #searchCount and #searchSuggestion elements on the page.
(function () {
    const form = document.querySelector('form[data-live-search]');
    if (!form) return;

    const apiUrl = form.dataset.liveSearch;
    const itemType = form.dataset.itemType;
    const results = document.getElementById('searchResults');
    const countEl = document.getElementById('searchCount');
    const suggestionEl = document.getElementById('searchSuggestion');
    const queryInput = form.querySelector('input[name="q"]');
    const spinner = document.getElementById('searchSpinner');

    let timer = null;
    let controller = null;

    function params() {
        const p = new URLSearchParams(new FormData(form));
        for (const [k, v] of [...p.entries()]) {
            if (!v) p.delete(k);
        }
        return p;
    }

    async function run() {
        const p = params();
        // Keep the URL shareable / back-button friendly.
        history.replaceState(null, '', p.toString() ? `?${p}` : location.pathname);

        p.set('type', itemType);
        if (controller) controller.abort();
        controller = new AbortController();
        if (spinner) spinner.classList.remove('d-none');

        try {
            const res = await fetch(`${apiUrl}?${p}`, { signal: controller.signal });
            if (!res.ok) throw new Error('Search failed');
            const data = await res.json();
            results.innerHTML = data.html;
            countEl.textContent = `${data.count} item${data.count === 1 ? '' : 's'}`;
            renderSuggestion(data.suggestion);
        } catch (err) {
            if (err.name !== 'AbortError') {
                countEl.textContent = 'Search unavailable, press Filter to retry.';
            }
        } finally {
            if (spinner) spinner.classList.add('d-none');
        }
    }

    function renderSuggestion(suggestion) {
        suggestionEl.replaceChildren();
        if (!suggestion) return;
        const link = document.createElement('a');
        link.href = '#';
        link.className = 'text-amber fw-semibold';
        link.textContent = suggestion;
        link.addEventListener('click', (e) => {
            e.preventDefault();
            queryInput.value = suggestion;
            run();
        });
        suggestionEl.append('Did you mean ', link, '? Showing close matches.');
    }

    function schedule(delay) {
        clearTimeout(timer);
        timer = setTimeout(run, delay);
    }

    form.addEventListener('input', (e) => schedule(e.target === queryInput ? 250 : 0));
    form.addEventListener('change', (e) => { if (e.target.tagName === 'SELECT' || e.target.type === 'date') schedule(0); });
    form.addEventListener('submit', (e) => { e.preventDefault(); schedule(0); });
})();
