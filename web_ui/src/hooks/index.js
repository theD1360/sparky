// Hooks barrel export. The speech hooks are imported directly by the components that use them so
// the heavy VITS / Whisper modules are only loaded when needed.
export { useSettings } from './useSettings';
