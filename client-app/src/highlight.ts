// A citation names a page, not a sentence. This finds the sentences closest to the answer.

const sentences = new Intl.Segmenter(undefined, { granularity: "sentence" });
const words = new Intl.Segmenter(undefined, { granularity: "word" });

export type Sentence = { text: string; marked: boolean };
export type Paragraph = { heading: boolean; sentences: Sentence[] };

const NUMBERED = /^((\d+[.)])+\d*\s|[-•*(])/;
const HEADING = /^(\d+\.)+\d*\s+\p{Lu}/u;

/** A PDF breaks its lines at the margin. Join those again, so the text fits any width. */
export function paragraphs(lines: string[]): string[] {
  const full = 0.85 * Math.max(...lines.map((line) => line.length));
  const out: string[] = [];
  let open = false;
  for (const line of lines) {
    if (open && line && !NUMBERED.test(line)) out[out.length - 1] += ` ${line}`;
    else if (line) out.push(line);
    open = line.length >= full && line.length > 40 && !/[.:!?]$/.test(line);
  }
  return out;
}

/** Marks at most three sentences, and none when nothing on the page clearly matches. */
export function highlight(lines: string[], answer: string): Paragraph[] {
  const wanted = keywords(answer);
  const page = paragraphs(lines).map((text) => ({
    heading: text.length < 60 && HEADING.test(text) && !/[.:]$/.test(text),
    sentences: [...sentences.segment(text)].map(({ segment }) => ({
      text: segment,
      words: keywords(segment),
    })),
  }));

  const all = page.flatMap((p) => (p.heading ? [] : p.sentences));
  const frequency = new Map<string, number>();
  for (const s of all) for (const w of s.words) frequency.set(w, (frequency.get(w) ?? 0) + 1);
  const scores = new Map(
    all.map((s) => {
      const shared = [...s.words].filter((w) => wanted.has(w));
      const weight = shared.reduce((sum, w) => sum + 1 / frequency.get(w)!, 0);
      return [s, shared.length < 2 ? 0 : weight / Math.sqrt(s.words.size)];
    }),
  );
  const top = [...scores.values()].sort((a, b) => b - a).slice(0, 3);
  const least = Math.max(0.6 * (top[0] ?? 0), top[top.length - 1] ?? 0);

  return page.map((p) => ({
    heading: p.heading,
    sentences: join(
      p.sentences.map((s) => {
        const score = scores.get(s) ?? 0;
        return { text: s.text, marked: score > 0 && score >= least };
      }),
    ),
  }));
}

/** Neighbours with the same mark become one, so a highlight has no gaps. */
function join(parts: Sentence[]): Sentence[] {
  const out: Sentence[] = [];
  for (const part of parts) {
    const last = out[out.length - 1];
    if (last?.marked === part.marked) last.text += part.text;
    else out.push({ ...part });
  }
  return out;
}

function keywords(text: string): Set<string> {
  const found = new Set<string>();
  for (const { segment, isWordLike } of words.segment(text.toLowerCase())) {
    // Short Latin words are mostly "the" and "of". Short numbers and Thai words carry meaning.
    if (isWordLike && !/^[a-z]{1,3}$/.test(segment)) found.add(segment.replaceAll(",", ""));
  }
  return found;
}
