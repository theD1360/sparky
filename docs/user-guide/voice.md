# Voice input and output

This page explains how to dictate messages and have replies read aloud, what is downloaded to your browser, and the settings that control it.

Both features run in your browser. Speech recognition uses a Whisper model and speech output uses a VITS voice. Neither sends audio to the Sparky server.

## Turn it on

1. Open **Settings** from the account menu (your name at the bottom of the sidebar) and go to **General**.
2. In the **Voice** group, switch on **Auto-speak responses** to hear replies read aloud.
3. Choose a **Speech language**: English (US), English (UK), Spanish, French, German, Italian, Portuguese (Brazil), Japanese, Korean or Chinese (Simplified).
4. Choose a **Text-to-speech voice**. Use **Downloaded voices** to download or remove voices. A voice must be downloaded before it can speak. The default is `en_US-hfc_female-medium`.

## Dictate a message

1. Choose the microphone in the message box. The first time, your browser asks for microphone permission, and Sparky downloads the speech recognition model (`Xenova/whisper-tiny` by default). A spinner shows while it loads.
2. Speak. A live transcript shows in the message box.
3. After 2 seconds of silence, the transcript is processed and sent as your message. The microphone stays on for the next sentence.
4. While Sparky speaks its reply, listening pauses so Sparky does not hear itself. It resumes when the reply ends.
5. Choose the microphone again to stop. Use **Discard transcript** to throw away text you do not want to send.

If the browser has no microphone support or no WebAssembly, the microphone is disabled with the tooltip "Speech recognition not supported in this browser".

## What gets downloaded

| What | Size (approximate) | From | Stored in |
|------|-------------------|------|-----------|
| Whisper speech model | tens of megabytes for `whisper-tiny` | Hugging Face (`huggingface.co`) | Loaded each time you first use dictation after a page load. See the note below. |
| Each text-to-speech voice | roughly 10 to 50 MB | The voice host used by `@diffusionstudio/vits-web` | The browser's Origin Private File System |

A network that blocks `huggingface.co` stops speech recognition from loading. Downloaded voices are kept and reused. The web UI turns off the transformers.js browser cache for the Whisper model (`useBrowserCache = false` in `web_ui/src/utils/transformersConfig.js`), so the model is requested again after every page load. Your browser's ordinary HTTP cache can still serve it. Not measured. The page must run on `http://localhost` or HTTPS for the browser to allow the microphone.

The development server sends the headers `Cross-Origin-Opener-Policy` and `Cross-Origin-Embedder-Policy`, which let the speech model use faster threaded code. A production build that does not send them still works but may be slower, and the browser console says so.

## Settings summary

| Setting | Location | Default |
|---------|----------|---------|
| Auto-speak responses | Settings, General | Off |
| Speech language | Settings, General | English (US) |
| Text-to-speech voice | Settings, General | `en_US-hfc_female-medium` |
| Speech recognition model | stored setting `sttModel` | `Xenova/whisper-tiny` |

Settings are stored in your browser, not on the server.

## Problems

See [Troubleshooting: voice](../operations/troubleshooting.md#voice).
