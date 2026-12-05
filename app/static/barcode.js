export async function startBarcodeScanner(video, { onResult, onError } = {}) {
  const Detector = window.BarcodeDetector;
  const getUserMedia = navigator.mediaDevices?.getUserMedia?.bind(navigator.mediaDevices);
  if (typeof Detector !== 'function' || !getUserMedia) throw new Error('Scanner is unavailable.');

  const stream = await getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' } } });
  let active = true;
  let timer = null;
  let failures = 0;
  const stop = () => {
    if (!active) return;
    active = false;
    clearTimeout(timer);
    for (const track of stream.getTracks()) track.stop();
    video.pause();
    video.srcObject = null;
    video.hidden = true;
  };

  try {
    const detector = new Detector();
    video.srcObject = stream;
    video.hidden = false;
    await video.play();
    const scan = async () => {
      if (!active) return;
      try {
        const codes = await detector.detect(video);
        failures = 0;
        const rawValue = codes.find(code => typeof code.rawValue === 'string' && code.rawValue.trim())?.rawValue;
        if (rawValue) {
          const value = rawValue.trim();
          stop();
          onResult?.(value);
          return;
        }
      } catch {
        failures++;
        if (failures >= 5) {
          stop();
          onError?.();
          return;
        }
      }
      timer = setTimeout(scan, 180);
    };
    timer = setTimeout(scan, 0);
    return { stop };
  } catch (error) {
    stop();
    throw error;
  }
}
