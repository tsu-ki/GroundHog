// The notices of everything this site is built from, for whoever has only the site and not the repository.
import apache from "../../LICENSE-ADEMARK?raw";
import notices from "../../THIRD_PARTY.md?raw";
import ofl from "../../node_modules/@fontsource-variable/doto/LICENSE?raw";

// The four fonts share this licence. Only the line with the copyright differs, and THIRD_PARTY.md has all four.
const fonts = ofl.slice(ofl.indexOf("\n") + 1);

export const GET = () => new Response(`${notices}\n${apache}\n${fonts}`, { headers: { "Content-Type": "text/plain; charset=utf-8" } });
