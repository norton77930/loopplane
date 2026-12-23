/**
 * What of a reply that is still streaming may be drawn, so that a table is not shown half built.
 *
 * The unfinished last line of a table is left out, and a header line that starts with "|" waits
 * until the line under it shows whether it is a table. Other text with "|" in it is drawn as it
 * arrives. A reply that has ended is not passed through here: all of it is drawn.
 */

/** A code fence; a backtick in what follows backticks makes the line inline code instead. */
const FENCE = /^\s*(`{3,}(?=[^`]*$)|~{3,})(.*)$/;
/** The row under a header, complete: dashes, each with optional colons, between pipes. */
const DELIMITER = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
/** Nothing yet that a delimiter row could not have. */
const DELIMITER_SO_FAR = /^[|:\-\s]*$/;
/** A heading, quote, fence or list item ends a table above it. */
const NEW_BLOCK = /^\s*(#|>|```|~~~|[-*+] |\d+[.)] )/;
/** Four spaces or more would make it code. */
const LEADING_PIPE = /^ {0,3}\|/;

const unquoted = (line: string) => line.replace(/^(?: {0,3}> ?)+/, "");

export function settledMarkdown(text: string): string {
  const lines = text.split("\n");
  // The line still being written; empty when the text ends with a newline.
  const last = lines.length - 1;
  let fence = "";
  let table = false;
  for (let index = 0; index < last; index++) {
    const line = unquoted(lines[index]);
    const mark = FENCE.exec(line);
    if (fence) {
      if (mark && mark[1].startsWith(fence) && !mark[2].trim()) fence = "";
    } else if (mark) {
      fence = mark[1];
      table = false;
    } else if (!line.trim()) table = false;
    else if (!table && index > 0 && DELIMITER.test(line) && unquoted(lines[index - 1]).includes("|")) table = true;
    else if (NEW_BLOCK.test(line)) table = false;
  }
  if (fence) return text;

  const partial = unquoted(lines[last]);
  const upTo = (count: number) => lines.slice(0, count).map((line) => `${line}\n`).join("");
  if (table) return partial.trim() && !NEW_BLOCK.test(partial) ? upTo(last) : text;
  const above = last > 0 ? unquoted(lines[last - 1]) : "";
  // The line under one with "|" may still turn out to be its delimiter row.
  if (above.includes("|") && DELIMITER_SO_FAR.test(partial)) return upTo(LEADING_PIPE.test(above) ? last - 1 : last);
  return LEADING_PIPE.test(partial) ? upTo(last) : text;
}
