// "Auto-Fill" button on report forms: sends the chosen photo to the analyzer and fills the fields.
// The same (or a duplicate) image can be analysed any number of times.
(function () {
    const btn = document.getElementById('aiAnalyzeBtn');
    if (!btn) return;

    const fileInput = document.getElementById('image');
    const statusEl = document.getElementById('aiStatus');
    let requestId = 0;

    function setStatus(text, cls) {
        statusEl.textContent = text;
        statusEl.className = `${cls} d-block mt-1`;
    }

    // A new pick (even of the same file) clears the previous result message.
    fileInput.addEventListener('change', () => setStatus('', 'text-muted'));

    btn.addEventListener('click', async function () {
        const file = fileInput.files && fileInput.files[0];
        if (!file) {
            setStatus('Please select an image first.', 'text-warning');
            return;
        }

        // Read the file now, into memory. If it was replaced or changed on disk after it was
        // chosen (common with re-saved screenshots or duplicate file names), the browser's
        // handle is stale and the upload would silently fail.
        let snapshot;
        try {
            const bytes = await file.arrayBuffer();
            snapshot = new File([bytes], file.name, { type: file.type || 'application/octet-stream' });
        } catch (err) {
            fileInput.value = '';  // so choosing the same file again fires "change"
            setStatus('This file changed after it was selected. Please choose the image again.', 'text-danger');
            return;
        }

        const formData = new FormData();
        formData.append('image', snapshot);

        const thisRequest = ++requestId;
        btn.disabled = true;
        setStatus('Analyzing image...', 'text-amber');

        try {
            const res = await fetch(btn.dataset.url, { method: 'POST', body: formData });
            let data = {};
            try {
                data = await res.json();
            } catch (parseErr) {
                // Non-JSON reply (e.g. a server error page); fall through to the generic message.
            }
            if (thisRequest !== requestId) return;  // a newer analysis superseded this one

            if (!res.ok) {
                setStatus(data.error || `Could not analyze image (HTTP ${res.status}). Please try again.`, 'text-danger');
                return;
            }

            if (data.title) document.getElementById('title').value = data.title;
            if (data.category) {
                const select = document.getElementById('category');
                if ([...select.options].some(o => o.value === data.category)) select.value = data.category;
            }
            if (data.incident_date) document.getElementById('incident_date').value = data.incident_date;
            if (data.description) document.getElementById('description').value = data.description;

            setStatus(data.source === 'gemini'
                ? 'Fields auto-filled using Gemini AI. Please review before submitting.'
                : 'Fields auto-filled locally (set GEMINI_API_KEY for full AI vision).', 'text-success');
        } catch (err) {
            if (thisRequest === requestId) {
                setStatus('Failed to analyze image. Check your connection and try again, or fill the fields manually.', 'text-danger');
            }
        } finally {
            if (thisRequest === requestId) btn.disabled = false;
        }
    });
})();
