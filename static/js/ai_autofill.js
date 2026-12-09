// "Auto-Fill" button on report forms: sends the chosen photo to the analyzer and fills the fields.
(function () {
    const btn = document.getElementById('aiAnalyzeBtn');
    if (!btn) return;

    btn.addEventListener('click', async function () {
        const fileInput = document.getElementById('image');
        const statusEl = document.getElementById('aiStatus');

        if (!fileInput.files || !fileInput.files[0]) {
            statusEl.textContent = 'Please select an image first.';
            statusEl.className = 'text-warning d-block mt-1';
            return;
        }

        const formData = new FormData();
        formData.append('image', fileInput.files[0]);

        btn.disabled = true;
        statusEl.textContent = 'Analyzing image...';
        statusEl.className = 'text-amber d-block mt-1';

        try {
            const res = await fetch(btn.dataset.url, { method: 'POST', body: formData });
            const data = await res.json();

            if (!res.ok) {
                statusEl.textContent = data.error || 'Could not analyze image.';
                statusEl.className = 'text-danger d-block mt-1';
                return;
            }

            if (data.title) document.getElementById('title').value = data.title;
            if (data.category) document.getElementById('category').value = data.category;
            if (data.incident_date) document.getElementById('incident_date').value = data.incident_date;
            if (data.description) document.getElementById('description').value = data.description;

            statusEl.textContent = data.source === 'gemini'
                ? 'Fields auto-filled using Gemini AI. Please review before submitting.'
                : 'Fields auto-filled locally (set GEMINI_API_KEY for full AI vision).';
            statusEl.className = 'text-success d-block mt-1';
        } catch (err) {
            statusEl.textContent = 'Failed to analyze image. Please fill the fields manually.';
            statusEl.className = 'text-danger d-block mt-1';
        } finally {
            btn.disabled = false;
        }
    });
})();
