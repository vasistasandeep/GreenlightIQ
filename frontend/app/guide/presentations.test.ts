import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { DECKS } from "./presentations";

/**
 * Guards the presentation decks served from public/presentations:
 *  - each public copy matches its source in the repo's presentation/ folder
 *    (run `npm run sync:presentations` to refresh),
 *  - the slide counts shown on the guide match the files,
 *  - both decks quote the same dashboard figures.
 */

const sourceDir = resolve(process.cwd(), "../presentation");
const publicDir = resolve(process.cwd(), "public/presentations");

const read = (p: string) => readFileSync(p, "utf8").replace(/\r\n/g, "\n");
const countSlides = (html: string) =>
  (html.match(/<section class="slide/g) ?? []).length;
const figures = (html: string) =>
  [...html.matchAll(/data-count="([^"]+)"/g)].map((m) => m[1]);

describe("presentation decks", () => {
  for (const d of DECKS) {
    it(`${d.file}: the public copy exists and has ${d.slides} slides`, () => {
      const p = resolve(publicDir, d.file);
      expect(existsSync(p)).toBe(true);
      expect(countSlides(read(p))).toBe(d.slides);
    });

    it.skipIf(!existsSync(sourceDir))(
      `${d.file}: the public copy matches the source deck`,
      () => {
        expect(read(resolve(publicDir, d.file))).toBe(
          read(resolve(sourceDir, d.file)),
        );
      },
    );
  }

  it("both decks quote the same dashboard figures", () => {
    const [pitch, tour] = DECKS.map((d) => figures(read(resolve(publicDir, d.file))));
    expect(pitch.length).toBeGreaterThan(0);
    expect(tour).toEqual(pitch);
  });
});