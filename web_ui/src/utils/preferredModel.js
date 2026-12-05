// The model the user last picked, remembered per browser so new chats start with it.
const KEY = 'sparky_preferred_model';

export function readPreferredModel() {
  try {
    return window.localStorage.getItem(KEY) || null;
  } catch (error) {
    return null;
  }
}

export function writePreferredModel(model) {
  try {
    if (model) {
      window.localStorage.setItem(KEY, model);
    } else {
      window.localStorage.removeItem(KEY);
    }
  } catch (error) {
    // Storage unavailable (private mode, quota): the choice just won't persist.
  }
}
