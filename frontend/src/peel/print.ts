/**
 * Prints the HTML label on a canvas, word by word, where the browser placed it.
 * The canvas is only a picture: the HTML stays in the page as the real text.
 */
export function printLabel(
  pack: HTMLElement,
  scale: number,
): HTMLCanvasElement {
  const width = pack.offsetWidth;
  const height = pack.offsetHeight;
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("No 2D canvas");
  ctx.scale(canvas.width / width, canvas.height / height);

  const origin = pack.getBoundingClientRect();
  const color = (name: string) => getComputedStyle(pack).getPropertyValue(name);
  ctx.fillStyle = color("--label");
  ctx.fillRect(0, 0, width, height);
  const band = pack.querySelector(".label-inside")?.getBoundingClientRect();
  if (band) {
    ctx.fillStyle = color("--label-dark");
    ctx.fillRect(0, band.top - origin.top, width, height);
  }
  ctx.strokeStyle = color("--label-ink");
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.roundRect(12, 12, width - 24, height - 24, 20);
  ctx.stroke();

  const put = (text: string, box: DOMRect | undefined) => {
    if (!box) return;
    const m = ctx.measureText(text);
    const spare =
      box.height - m.fontBoundingBoxAscent - m.fontBoundingBoxDescent;
    ctx.fillText(
      text,
      box.left - origin.left,
      box.top - origin.top + spare / 2 + m.fontBoundingBoxAscent,
    );
  };

  const range = document.createRange();
  for (const part of pack.querySelectorAll(".says, .label-inside")) {
    const nodes = document.createTreeWalker(part, NodeFilter.SHOW_TEXT);
    for (let node = nodes.nextNode(); node; node = nodes.nextNode()) {
      const text = node.nodeValue ?? "";
      const style = getComputedStyle(node.parentElement ?? pack);
      ctx.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      ctx.letterSpacing =
        style.letterSpacing === "normal" ? "0px" : style.letterSpacing;
      ctx.fillStyle = style.color;
      for (const word of text.matchAll(/\S+/g)) {
        const start = word.index;
        range.setStart(node, start);
        range.setEnd(node, start + word[0].length);
        const boxes = range.getClientRects();
        if (boxes.length < 2) {
          put(word[0], boxes[0]);
          continue;
        }
        // A long word broken over two lines: place it character by character.
        let at = start;
        for (const char of word[0]) {
          range.setStart(node, at);
          at += char.length;
          range.setEnd(node, at);
          put(char, range.getClientRects()[0]);
        }
      }
    }
  }
  return canvas;
}
