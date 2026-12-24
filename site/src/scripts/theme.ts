// Which colours the page shows: the choice in data-theme, or else the system's.
// Chromium drops the change event of a list that is read just before it, so nothing may read this one in every frame.
export const system = matchMedia("(prefers-color-scheme: dark)");
export const isDark = () => (document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : system.matches);
