import { useEffect, useRef, useState } from "react";
import { BrowserMultiFormatReader, type IScannerControls } from "@zxing/browser";

/** Camera scanner (QR + GS1 DataMatrix via ZXing) and NFC reader (Web NFC, Android Chrome).
 *  Calls onResult with the decoded text (verify URL, GS1 element string, or NDEF text/URL record). */
export default function Scanner({ onResult }: { onResult: (text: string) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [err, setErr] = useState("");
  const [nfc, setNfc] = useState<"idle" | "listening" | "unsupported">("NDEFReader" in window ? "idle" : "unsupported");

  useEffect(() => {
    let controls: IScannerControls | undefined;
    let stopped = false;
    const reader = new BrowserMultiFormatReader();
    reader
      .decodeFromVideoDevice(undefined, video.current!, (result, _e, c) => {
        if (result && !stopped) {
          stopped = true;
          c.stop();
          onResult(result.getText());
        }
      })
      .then((c) => {
        controls = c;
        if (stopped) c.stop();
      })
      .catch((e: Error) => setErr(e.name === "NotAllowedError" ? "Camera permission denied." : `Camera unavailable: ${e.message}`));
    return () => {
      stopped = true;
      controls?.stop();
    };
  }, [onResult]);

  const readNfc = async () => {
    try {
      // Web NFC: NDEF tags written by PharmaChain carry the verify URL (URL record) or a GS1 string (text record).
      const NDEF = (window as unknown as { NDEFReader: new () => { scan: () => Promise<void>; onreading: (ev: { message: { records: { recordType: string; data: DataView; encoding?: string }[] } }) => void } }).NDEFReader;
      const r = new NDEF();
      await r.scan();
      setNfc("listening");
      r.onreading = (ev) => {
        for (const rec of ev.message.records) {
          if (rec.recordType === "url" || rec.recordType === "text" || rec.recordType === "absolute-url") {
            onResult(new TextDecoder(rec.encoding || "utf-8").decode(rec.data));
            return;
          }
        }
      };
    } catch (e) {
      setErr(`NFC: ${(e as Error).message}`);
    }
  };

  return (
    <div className="scanner">
      <video ref={video} muted playsInline />
      <div className="scanner-side">
        <p className="small">Point the camera at the QR code or GS1 DataMatrix on the box.</p>
        {nfc === "unsupported" ? (
          <p className="muted small">NFC reading needs Chrome on Android (Web NFC). On other devices, scan the printed code.</p>
        ) : (
          <button className="btn" onClick={readNfc} disabled={nfc === "listening"}>{nfc === "listening" ? "Hold the tag near the phone…" : "📶 Read NFC tag"}</button>
        )}
        {err && <p className="err small">{err}</p>}
      </div>
    </div>
  );
}
