/**
 * Delivery policy — *when* it is safe to change what is on the screen.
 *
 * Byte-for-byte TypeScript port of `clara/delivery.py` with zero runtime
 * dependencies. Keeps streamed LLM output from reflowing under magnifier
 * lenses (8x-45x), stuttering in screen-reader live regions, or committing
 * half-clauses that temporarily invert meaning ("You do not" before "...need to pay").
 *
 * Two tested invariants:
 *   1. Concatenating every committed chunk reproduces the input byte for byte.
 *   2. For `sentence`, `block`, and `complete`, chunking does not depend on
 *      network packet arrival sizes.
 */

export const RAW = "raw" as const;
export const SENTENCE = "sentence" as const;
export const BLOCK = "block" as const;
export const COMPLETE = "complete" as const;

export const POLICIES = [RAW, SENTENCE, BLOCK, COMPLETE] as const;
export type DeliveryPolicy = (typeof POLICIES)[number];

export const DEFAULT_POLICY: DeliveryPolicy = COMPLETE;

const BLOCK_BREAK = /\n[ \t]*\n/g;
const SENT_END = /[.!?…]+["'»”’)\]]*(?=\s)/g;
const FENCE = /^[ \t]{0,3}(`{3,}|~{3,})/gm;
const BLOCK_LINE = /^[ \t]{0,3}(?:#{1,6}[ \t]|[-*+][ \t]|\d{1,9}[.)][ \t]|>)/;
const LETTER = /\p{L}/u;
const ALNUM = /[\p{L}\p{N}]/u;

function fencedSpans(s: string): Array<[number, number]> {
  const spans: Array<[number, number]> = [];
  let openAt: number | null = null;
  let marker = "";
  FENCE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = FENCE.exec(s)) !== null) {
    const first = m[1]?.[0] ?? "";
    if (openAt === null) {
      openAt = m.index;
      marker = first;
    } else if (first === marker) {
      const nl = s.indexOf("\n", m.index + m[0].length);
      spans.push([openAt, nl === -1 ? s.length : nl + 1]);
      openAt = null;
    }
  }
  if (openAt !== null) {
    spans.push([openAt, Number.POSITIVE_INFINITY]);
  }
  return spans;
}

function countOccurrences(s: string, sub: string): number {
  let count = 0;
  let pos = 0;
  while ((pos = s.indexOf(sub, pos)) !== -1) {
    count += 1;
    pos += sub.length;
  }
  return count;
}

function inlineOpen(s: string): boolean {
  if (countOccurrences(s, "`") % 2 !== 0 || countOccurrences(s, "**") % 2 !== 0) {
    return true;
  }
  if (countOccurrences(s, "[") !== countOccurrences(s, "]")) {
    return true;
  }
  const target = s.lastIndexOf("](");
  return target !== -1 && s.lastIndexOf(")") < target;
}

function isInitial(s: string, i: number): boolean {
  const j = i - 1;
  if (j < 0) return false;
  const ch = s[j];
  if (!ch || !LETTER.test(ch)) return false;
  if (j === 0) return true;
  const prev = s[j - 1];
  return !prev || !ALNUM.test(prev);
}

function lineStart(s: string, i: number): number {
  return s.lastIndexOf("\n", i - 1) + 1;
}

export class Delivery {
  readonly policy: DeliveryPolicy;
  commits = 0;
  private _pending = "";
  private _frozen = false;

  constructor(policy: DeliveryPolicy = DEFAULT_POLICY) {
    if (!POLICIES.includes(policy)) {
      throw new Error(`unknown delivery policy: ${JSON.stringify(policy)} (expected one of ${POLICIES.join(", ")})`);
    }
    this.policy = policy;
  }

  get frozen(): boolean {
    return this._frozen;
  }

  get pending(): string {
    return this._pending;
  }

  feed(delta: string): string[] {
    this._pending += delta || "";
    if (this._frozen || this.policy === COMPLETE || !this._pending) {
      return [];
    }
    if (this.policy === RAW) {
      return [this.take(this._pending.length)];
    }
    const out: string[] = [];
    let cut: number;
    while ((cut = this.boundary(this._pending)) > 0) {
      out.push(this.take(cut));
    }
    return out;
  }

  close(): string {
    this._frozen = false;
    return this.take(this._pending.length);
  }

  /** "Stop updating": hold the screen still while generation continues. */
  freeze(): void {
    this._frozen = true;
  }

  /** Resume updating and return any safe units accumulated while frozen. */
  thaw(): string[] {
    this._frozen = false;
    return this.feed("");
  }

  private take(cut: number): string {
    if (cut <= 0) return "";
    const out = this._pending.slice(0, cut);
    this._pending = this._pending.slice(cut);
    this.commits += 1;
    return out;
  }

  private boundary(s: string): number {
    const unsafe = fencedSpans(s);
    for (const i of this.candidates(s)) {
      if (unsafe.some(([a, b]) => a < i && i < b)) {
        continue;
      }
      if (inlineOpen(s.slice(0, i))) {
        continue;
      }
      return i;
    }
    return 0;
  }

  private candidates(s: string): number[] {
    const cuts = new Set<number>();
    BLOCK_BREAK.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = BLOCK_BREAK.exec(s)) !== null) {
      cuts.add(m.index + m[0].length);
    }
    if (this.policy === BLOCK) {
      return [...cuts].sort((a, b) => a - b);
    }
    SENT_END.lastIndex = 0;
    while ((m = SENT_END.exec(s)) !== null) {
      if (s[m.index] === "." && isInitial(s, m.index)) {
        continue;
      }
      if (BLOCK_LINE.test(s.slice(lineStart(s, m.index)))) {
        continue;
      }
      cuts.add(m.index + m[0].length);
    }
    return [...cuts].sort((a, b) => a - b);
  }
}

export function plan(
  text: string,
  policy: DeliveryPolicy = DEFAULT_POLICY,
  arrival = 8,
): string[] {
  const d = new Delivery(policy);
  const out: string[] = [];
  for (let i = 0; i < text.length; i += arrival) {
    out.push(...d.feed(text.slice(i, i + arrival)));
  }
  const last = d.close();
  if (last) {
    out.push(last);
  }
  return out;
}
