// A received file name is hostile until proven otherwise. Same rules as check_name in
// file_manager.py; tests run one shared list through both.
import { utf8 } from "./bytes.js";
import { VaultError } from "./errors.js";

const FORBIDDEN = /[/\\<>:"|?*]/u;
// Control, invisible or direction-changing characters, lone surrogates, line separators: they can
// make "exe.txt" look like something else.
const INVISIBLE = /[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}\u115f\u1160\u3164\uffa0\u2800\u034f]/u;
const DEVICE = /^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(COM|LPT)[1-9¹²³])$/u;

export function checkName(name) {
  const refuse = (why) => new VaultError("bad_name", why);
  if (!name || name === "." || name === ".." || /[.\s]$/u.test(name)) throw refuse("unsafe");
  if (FORBIDDEN.test(name) || INVISIBLE.test(name)) throw refuse("forbidden character");
  if (/\s{3}/u.test(name)) throw refuse("too many spaces"); // "bill.pdf        .exe"
  if (DEVICE.test(name.split(".")[0].replace(/ +$/, "").toUpperCase())) throw refuse("reserved");
  if (utf8(name).length > 240) throw refuse("too long");
  return name;
}
