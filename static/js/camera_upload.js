document.querySelectorAll('[data-camera-upload]').forEach(widget => {
    const input = document.getElementById(widget.dataset.target);
    const video = widget.querySelector('[data-camera-video]');
    const panel = widget.querySelector('[data-camera-panel]');
    const status = widget.querySelector('[data-camera-status]');
    const open = widget.querySelector('[data-camera-open]');
    const capture = widget.querySelector('[data-camera-capture]');
    const native = widget.querySelector('[data-camera-native]');
    let stream;
    let request = 0;
    function stop() {
        request++;
        if (stream) stream.getTracks().forEach(track => track.stop());
        stream = null;
        video.srcObject = null;
        panel.hidden = true;
        open.disabled = false;
    }
    function selectPhoto(file) {
        if (!file) return;
        if (file.size > 5 * 1024 * 1024) {
            status.textContent = 'Photo exceeds 5 MB. Please try again.';
            return;
        }
        const transfer = new DataTransfer();
        transfer.items.add(file);
        input.files = transfer.files;
        input.dispatchEvent(new Event('change', { bubbles: true }));
        status.textContent = 'Photo selected. Submit the form to upload it.';
    }
    open.addEventListener('click', async () => {
        status.textContent = '';
        if (!navigator.mediaDevices?.getUserMedia) {
            native.click();
            return;
        }
        open.disabled = true;
        const current = ++request;
        try {
            const camera = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false });
            if (current !== request) {
                camera.getTracks().forEach(track => track.stop());
                return;
            }
            stream = camera;
            video.srcObject = stream;
            panel.hidden = false;
            await video.play();
        } catch (error) {
            stop();
            status.textContent = 'Camera unavailable. Allow camera access or choose an image using the upload field.';
        }
    });
    capture.addEventListener('click', () => {
        if (!video.videoWidth) {
            status.textContent = 'Camera is starting. Please try again in a moment.';
            return;
        }
        const canvas = document.createElement('canvas');
        const scale = Math.min(1, 1920 / Math.max(video.videoWidth, video.videoHeight));
        canvas.width = Math.round(video.videoWidth * scale);
        canvas.height = Math.round(video.videoHeight * scale);
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        capture.disabled = true;
        canvas.toBlob(blob => {
            capture.disabled = false;
            if (!blob) {
                status.textContent = 'Unable to capture photo. Please try again.';
                return;
            }
            selectPhoto(new File([blob], 'camera-photo.jpg', { type: 'image/jpeg' }));
            stop();
        }, 'image/jpeg', 0.9);
    });
    widget.querySelector('[data-camera-cancel]').addEventListener('click', stop);
    native.addEventListener('change', () => { selectPhoto(native.files[0]); native.value = ''; });
    input.form.addEventListener('submit', stop);
    window.addEventListener('pagehide', stop);
});
