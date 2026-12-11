/**
 * CJK-friendly `**` emphasis for assistant markdown (#84).
 *
 * CommonMark only lets a `**` close when it is right-flanking. Chinese replies write
 * `**建議修法:**Windows`: the closing `**` follows punctuation and precedes a letter, so it is
 * neither, and the asterisks render literally. This remark plugin runs after parsing and pairs the
 * `**` markers CommonMark left behind as literal text. Because it only looks at text nodes, code
 * spans, fenced blocks, raw URLs and autolinks are never touched, and escaped `\*\*` is skipped by
 * comparing each text node with its source. A pair is only converted when CJK text is involved, so
 * English emphasis behaves as before, and an unmatched (still streaming) `**` stays literal.
 */

interface MdNode {
  type: string;
  value?: string;
  url?: string;
  children?: MdNode[];
  position?: { start: { offset?: number }; end: { offset?: number } };
}

type Token = { kind: "node"; node: MdNode } | { kind: "mark"; before: string; after: string };

const CJK = /[\u2e80-\u2fdf\u3000-\u30ff\u3190-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]/u;
const SPACE = /^\s$/u;

/** A text node whose value is exactly its source slice (no escapes or entities rewritten). */
function isPlainText(node: MdNode, source: string): boolean {
  if (node.type !== "text" || typeof node.value !== "string" || !node.value.includes("**")) return false;
  const start = node.position?.start.offset;
  const end = node.position?.end.offset;
  return start !== undefined && end !== undefined && source.slice(start, end) === node.value;
}

function tokenize(children: MdNode[], source: string): Token[] {
  const tokens: Token[] = [];
  for (const child of children) {
    if (!isPlainText(child, source)) {
      tokens.push({ kind: "node", node: child });
      continue;
    }
    const parts = (child.value as string).split("**");
    parts.forEach((part, index) => {
      if (part) tokens.push({ kind: "node", node: { type: "text", value: part } });
      if (index < parts.length - 1) tokens.push({ kind: "mark", before: "", after: "" });
    });
  }
  // The character on each side of a marker: a neighbouring non-text node counts as a word
  // character, the edge of the paragraph as whitespace.
  const edge = (token: Token | undefined, side: "first" | "last"): string => {
    if (!token) return " ";
    if (token.kind === "mark") return "*";
    if (token.node.type !== "text") return "x";
    const value = token.node.value ?? "";
    return (side === "first" ? Array.from(value)[0] : Array.from(value).pop()) ?? " ";
  };
  tokens.forEach((token, index) => {
    if (token.kind !== "mark") return;
    token.before = edge(tokens[index - 1], "last");
    token.after = edge(tokens[index + 1], "first");
  });
  return tokens;
}

function textOf(token: Token): string {
  if (token.kind === "mark") return "";
  return token.node.type === "text" ? (token.node.value ?? "") : "";
}

/** Pair markers with a stack; returns the indexes of the markers to turn into emphasis. */
function pair(tokens: Token[]): Map<number, number> {
  const pairs = new Map<number, number>();
  const open: number[] = [];
  tokens.forEach((token, index) => {
    if (token.kind !== "mark") return;
    const canClose = !SPACE.test(token.before) && token.before !== "*" && open.length > 0;
    const canOpen = !SPACE.test(token.after) && token.after !== "*";
    if (canClose) {
      const from = open.pop() as number;
      const opener = tokens[from] as Extract<Token, { kind: "mark" }>;
      const inner = tokens.slice(from + 1, index).map(textOf).join("");
      if (inner.length > 0 && CJK.test(opener.before + inner + token.after)) pairs.set(from, index);
    } else if (canOpen) {
      open.push(index);
    }
  });
  return pairs;
}

function rebuild(tokens: Token[], pairs: Map<number, number>): MdNode[] {
  const closers = new Set(pairs.values());
  const stack: MdNode[][] = [[]];
  tokens.forEach((token, index) => {
    const top = stack[stack.length - 1] as MdNode[];
    if (token.kind === "node") {
      top.push(token.node);
    } else if (pairs.has(index)) {
      stack.push([]);
    } else if (closers.has(index)) {
      const inner = stack.pop() as MdNode[];
      (stack[stack.length - 1] as MdNode[]).push({ type: "strong", children: inner });
    } else {
      top.push({ type: "text", value: "**" });
    }
  });
  return stack[0] as MdNode[];
}

function isAutolink(node: MdNode): boolean {
  return node.type === "link" && node.children?.length === 1 && node.children[0]?.value === node.url;
}

function visit(node: MdNode, source: string): void {
  const children = node.children;
  if (!children || node.type === "code" || node.type === "inlineCode" || isAutolink(node)) return;
  children.forEach((child) => visit(child, source));
  if (!children.some((child) => isPlainText(child, source))) return;
  const tokens = tokenize(children, source);
  const pairs = pair(tokens);
  if (pairs.size === 0) return;
  node.children = rebuild(tokens, pairs);
}

/** remark plugin: `unified().use(remarkCjkEmphasis)`. */
export function remarkCjkEmphasis() {
  return (tree: MdNode, file: { value?: unknown }): void => {
    visit(tree, typeof file.value === "string" ? file.value : "");
  };
}
