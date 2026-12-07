import { useEffect, useRef, useState } from "react";
import { BrowserMultiFormatReader, type IScannerControls } from "@zxing/browser";

/** Camera scanner (QR and GS1 DataMatrix through ZXing) and NFC reader (Web NFC, Chrome on Android). */
export default function Scanner({ onResult }: { onResult: (text: string) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [err, setErr] = useState("");
  const [nfc, setNfc] = useState<"idle" | "listening" | "unsupported">("NDEFReader" in window ? "idle" : "unsupported");

  useEffect(() => {
    let controls: IScannerControls | undefined;
    let stopped = false;
    new BrowserMultiFormatReader()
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
      .catch((e: Error) => setErr(e.name === "NotAllowedError" ? "Camera access was refused. Allow it in the browser, or type the code instead." : `No camera available (${e.message}).`));
    return () => {
      stopped = true;
      controls?.stop();
    };
  }, [onResult]);

  const readNfc = async () => {
    try {
      // PharmaChain NFC tags carry the verification URL (URL record) or the GS1 element string (text record).
      const NDEF = (window as unknown as { NDEFReader: new () => { scan: () => Promise<void>; onreading: (ev: { message: { records: { recordType: string; data: DataView; encoding?: string }[] } }) => void } }).NDEFReader;
      const r = new NDEF();
      await r.scan();
      setNfc("listening");
      r.onreading = (ev) => {
        for (const rec of ev.message.records) {
          if (["url", "text", "absolute-url"].includes(rec.recordType)) {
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
      <div className="viewport">
        <video ref={video} muted playsInline />
        <div className="reticle" />
      </div>
      <div>
        <h3>Scanner</h3>
        <p className="small">Frame the square code on the pack. Both the verification QR and the GS1 DataMatrix are read.</p>
        {nfc === "unsupported" ? (
          <p className="small muted">NFC reading requires Chrome on Android (Web NFC). On this device, scan the printed code.</p>
        ) : (
          <button className="btn" onClick={readNfc} disabled={nfc === "listening"}>{nfc === "listening" ? "Hold the pack against the phone…" : "Read an NFC tag"}</button>
        )}
        {err && <p className="err small">{err}</p>}
      </div>
    </div>
  );
}
