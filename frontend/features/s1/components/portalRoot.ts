/**
 * Where floating surfaces (popovers, menus, dropdown panels, drawers, dialogs that portal) render: inside the app
 * (`.s1-app`), so they keep its token scope, font, text colour and its rules for buttons and fields. The body only
 * when the app isn't on the page (a screen shown on its own, a test).
 */
export function portalRoot(): HTMLElement {
  return document.querySelector<HTMLElement>(".s1-app") ?? document.body;
}
