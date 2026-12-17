// Ссылки из Telegram и CLI используют фрагмент. Сервер получает только путь.
export function legacyTarget({ pathname, search, hash }: Location) {
  const paths: Record<string, string> = { "/doc": "/doc", "/incidents": "/incidents", "/spend": "/costs" };
  const target = paths[pathname.replace(/\/$/, "")];
  if (target) return "/#" + target + search;
  if (pathname === "/auth/") return "/auth" + hash;
}

export function isLanding({ pathname, hash }: Location) {
  return pathname === "/" && !hash.startsWith("#/");
}

export function sessionTarget(loc: Location, signedIn: boolean) {
  if (isLanding(loc)) return;
  // Назначение всегда внутри приложения. Вход по CLI сам убирает одноразовый токен.
  const hash = loc.hash.startsWith("#/") ? loc.hash : "";
  if (!signedIn) return "/auth" + (hash === "#/" ? "" : hash);
  return "/" + (hash && !hash.startsWith("#/cli-login?") ? hash : "#/");
}
