/**
 * The name a conversation goes by in the list, its tab and the header (#62).
 *
 * The stored title when there is one, else a plain "New conversation" in the window's
 * language. Never the start of the session id: it means nothing to a reader, and the three
 * places that name a conversation must say the same thing.
 */

type Translate = (key: string) => string;

export function sessionDisplayTitle(stored: string | null | undefined, t: Translate): string {
  const title = stored?.trim();
  return title ? title : t("sidebar.untitled");
}
