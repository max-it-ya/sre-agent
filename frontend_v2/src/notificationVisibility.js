export function getRequestStripClassName(visible, mobileLayout, route) {
  if (!visible) return null;
  const path = route.split("?")[0];
  return `pending-strip notify-strip${mobileLayout && path === "/" ? " chat-notify-strip" : ""}`;
}
