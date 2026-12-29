import { selectOrError, sleep } from "./utils.js";

declare class BarcodeDetector {
    static getSupportedFormats(): Promise<string[]>;
    constructor(options: { formats: string[] });
    detect(video: HTMLVideoElement): Promise<{ rawValue: string }[]>;
}

const handoutId = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;

export function setupHandoutScanner(): void {
    const form = selectOrError<HTMLFormElement>("#scan-form");
    const input = selectOrError<HTMLInputElement>("#handout-id");
    const start = selectOrError<HTMLButtonElement>("#start-camera");
    const stop = selectOrError<HTMLButtonElement>("#stop-camera");
    const video = selectOrError<HTMLVideoElement>("#camera");
    const error = selectOrError<HTMLElement>("#camera-error");

    let session: AbortController | undefined;
    function stopCamera(): void {
        session?.abort();
        session = undefined;
        video.srcObject = null;
        video.hidden = stop.hidden = true;
        start.disabled = false;
    }

    async function scan(signal: AbortSignal): Promise<void> {
        const detector = new BarcodeDetector({ formats: ["qr_code"] });
        const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
        const release = () => stream.getTracks().forEach(track => track.stop());
        if (signal !== session?.signal) {
            release();
            return;
        }
        signal.addEventListener("abort", release);
        video.srcObject = stream;
        video.hidden = false;
        await video.play();
        while (!signal.aborted) {
            const codes = await detector.detect(video);
            const match = codes.find(code => handoutId.test(code.rawValue));
            if (match) {
                signal.throwIfAborted();
                input.value = match.rawValue;
                form.requestSubmit();
                return;
            }
            await sleep(150);
        }
    }

    input.addEventListener("input", () => {
        if (handoutId.test(input.value.trim())) {
            form.requestSubmit();
        }
    });
    form.addEventListener("submit", event => {
        // Some scanners also send Enter after the final character.
        if (input.readOnly) {
            event.preventDefault();
            return;
        }
        input.readOnly = true;
        stopCamera();
    });
    window.addEventListener("pageshow", event => {
        if (!event.persisted) {
            return;
        }
        input.readOnly = false;
        input.value = "";
        input.focus();
    });
    if (typeof BarcodeDetector === "undefined" || !("mediaDevices" in navigator)) {
        return;
    }
    void BarcodeDetector.getSupportedFormats()
        .then(formats => {
            start.hidden = !formats.includes("qr_code");
        })
        .catch(() => {
            // The scanner and paste field still work without camera support.
        });
    start.addEventListener("click", () => {
        start.disabled = true;
        error.hidden = true;
        stop.hidden = false;
        session = new AbortController();
        const { signal } = session;
        void scan(signal).catch(() => {
            if (!signal.aborted) {
                stopCamera();
                error.hidden = false;
                input.focus();
            }
        });
    });
    stop.addEventListener("click", stopCamera);
    window.addEventListener("pagehide", stopCamera);
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            stopCamera();
        }
    });
}
