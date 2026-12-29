"use strict";
// Draws a review as a picture, on the reader's own device. It's ready before
// anyone taps Share, because iPhones refuse to share after a wait.
{
  const card = document.getElementById("card");
  const picture = card.querySelector("img");
  const status = card.querySelector("[role=status]");
  const include = card.querySelector("input");
  const review = card.querySelector("template")?.content.textContent.trim() ?? "";
  const [send, copy, keep] = ["send", "copy", "keep-file"].map((name) => card.querySelector(`[data-${name}]`));
  const { title, authors, finished } = card.dataset;
  const halves = Number(card.dataset.stars);

  // Always the dark look, so a card is the same whoever sends it.
  const PAPER = "#121a18", INK = "#e6edea", QUIET = "#9aaba4", LINE = "#33413c", GREEN = "#6fcdb3";
  const STAR = "#f0b83a", STAMP = "#ff8f93";
  const WIDTH = 1080, EDGE = 72, COVER = 340, GAP = 56;
  const BOOK = "Literata, Georgia, serif";
  const MONO = 'ui-monospace, "SF Mono", Menlo, "Roboto Mono", monospace';
  const star = new Path2D("M12 2.6l2.9 5.9 6.5.95-4.7 4.6 1.1 6.45L12 17.45 6.2 20.5l1.1-6.45-4.7-4.6 6.5-.95z");
  const canvas = document.createElement("canvas");
  const pen = canvas.getContext("2d");

  // Splits text into lines that fit, ending in "…" if there are too many.
  const lines = (text, font, width, most) => {
    pen.font = font;
    const fits = (line) => pen.measureText(line).width <= width;
    const done = [];
    for (const paragraph of text.split(/\n+/)) {
      let line = "";
      for (const word of paragraph.split(/\s+/).filter(Boolean)) {
        const longer = line ? `${line} ${word}` : word;
        if (fits(longer)) { line = longer; continue; }
        if (line) done.push(line);
        line = "";
        // A word too long for a line, or a language written without spaces.
        for (const letter of word) {
          if (line && !fits(line + letter)) { done.push(line); line = ""; }
          line += letter;
        }
      }
      if (line) done.push(line);
      if (done.length > most) break;
      done.push(""); // Space between paragraphs.
    }
    while (done.length && !done.at(-1)) done.pop();
    if (done.length <= most) return done;
    const cut = done.slice(0, most);
    while (cut.length && !cut.at(-1)) cut.pop();
    let last = [...cut.pop()];
    while (last.length && !fits(`${last.join("").trimEnd()}…`)) last.pop();
    return [...cut, `${last.join("").replace(/[\s.,;:]+$/, "")}…`];
  };
  const write = (rows, font, color, x, y, step) => {
    pen.font = font;
    pen.fillStyle = color;
    pen.textBaseline = "alphabetic";
    for (const row of rows) {
      y += row ? step : step / 2;
      if (row) pen.fillText(row, x, y - step * 0.28);
    }
    return y;
  };
  // The largest size at which a title takes few enough lines, with no word split.
  const fitted = (text, sizes, width, most) => {
    for (const size of sizes) {
      const font = `600 ${size}px ${BOOK}`;
      const rows = lines(text, font, width, most);
      const whole = text.split(/\s+/).every((word) => pen.measureText(word).width <= width);
      if ((whole && !rows.at(-1)?.endsWith("…")) || size === sizes.at(-1)) return { size, font, rows };
    }
  };

  const loadCover = async () => {
    for (const address of JSON.parse(card.dataset.covers)) {
      const image = new Image();
      image.src = address;
      try {
        await image.decode();
        return image;
      } catch { /* try the smaller one, then do without */ }
    }
    return null;
  };

  const drawCover = (image, y) => {
    const height = image ? Math.min(COVER * 1.7, COVER * image.naturalHeight / image.naturalWidth) : COVER * 1.5;
    pen.save();
    pen.beginPath();
    pen.roundRect(EDGE, y, COVER, height, [6, 14, 14, 6]);
    pen.shadowColor = "rgb(0 0 0 / .5)";
    pen.shadowBlur = 30;
    pen.shadowOffsetY = 10;
    pen.fillStyle = getComputedStyle(card).getPropertyValue("--cloth") || "#1f5c4d";
    pen.fill();
    pen.shadowColor = "transparent";
    pen.clip();
    if (image) {
      const scale = Math.max(COVER / image.naturalWidth, height / image.naturalHeight);
      const [w, h] = [image.naturalWidth * scale, image.naturalHeight * scale];
      pen.drawImage(image, EDGE + (COVER - w) / 2, y + (height - h) / 2, w, h);
    } else {
      pen.fillStyle = "rgb(0 0 0 / .28)";
      pen.fillRect(EDGE, y, 20, height);
      const name = fitted(title, [44, 38, 32, 26], COVER - 76, 7);
      write(name.rows, name.font, "#f4efe2", EDGE + 46, y + 32, name.size * 1.18);
      const by = `400 25px ${BOOK}`;
      write(lines(authors, by, COVER - 76, 1), by, "#f4efe2", EDGE + 46, y + height - 62, 34);
    }
    pen.restore();
    return height;
  };

  const draw = (image) => {
    const words = include?.checked ? review : "";
    const x = EDGE + COVER + GAP;
    const width = WIDTH - EDGE - x;
    const name = fitted(title, [66, 56, 48, 42], width, 5);
    const by = `400 36px ${BOOK}`;
    const byRows = lines(authors, by, width, 2);
    const size = words.length < 240 ? 44 : 38;
    const font = `400 ${size}px ${BOOK}`;
    const rows = lines(words, font, WIDTH - 2 * EDGE, 18);

    const beside = name.rows.length * name.size * 1.2 + 14 + byRows.length * 48
      + (halves ? 92 : 0) + (finished ? 96 : 0);
    const coverHeight = image ? Math.min(COVER * 1.7, COVER * image.naturalHeight / image.naturalWidth) : COVER * 1.5;
    const top = Math.max(coverHeight, beside);
    const step = size * 1.5;
    const text = rows.reduce((sum, row) => sum + (row ? step : step / 2), 0);
    canvas.width = WIDTH;
    canvas.height = Math.ceil(EDGE + top + (text ? 56 + text : 0) + EDGE);

    pen.fillStyle = PAPER;
    pen.fillRect(0, 0, WIDTH, canvas.height);
    pen.fillStyle = GREEN;
    pen.fillRect(0, 0, WIDTH, 10);
    drawCover(image, EDGE + (top - coverHeight) / 2);

    let y = EDGE + (top - beside) / 2;
    y = write(name.rows, name.font, INK, x, y, name.size * 1.2);
    y = write(byRows, by, QUIET, x, y + 14, 48);
    if (halves) {
      const across = 62;
      for (let i = 0; i < 5; i++) {
        pen.save();
        pen.translate(x - 5 + i * across, y + 24);
        pen.scale(across / 24, across / 24);
        const full = Math.min(1, Math.max(0, (halves - 2 * i) / 2));
        pen.fillStyle = LINE;
        pen.fill(star);
        pen.beginPath();
        pen.rect(0, 0, 24 * full, 24);
        pen.clip();
        pen.fillStyle = STAR;
        pen.fill(star);
        pen.restore();
      }
      y += 92;
    }
    if (finished) {
      const label = `FINISHED ${finished}`;
      pen.save();
      pen.font = `700 32px ${MONO}`;
      const fit = Math.min(1, (width - 10) / pen.measureText(label).width);
      pen.translate(x + 2, y + 74);
      pen.rotate(-0.035);
      pen.scale(fit, fit);
      pen.fillStyle = STAMP;
      pen.fillText(label, 0, 0);
      pen.restore();
    }
    if (text) write(rows, font, INK, EDGE, EDGE + top + 56, step);

    const said = [`${title}${authors ? ` by ${authors}` : ""}`];
    if (halves) said.push(`${halves / 2} out of 5 stars`);
    if (finished) said.push(`finished ${finished}`);
    picture.alt = `${said.join(", ")}.${words ? ` ${words}` : ""}`;
    return new Promise((ready) => canvas.toBlob(ready, "image/png"));
  };

  const filename = `${title.replace(/[^\p{L}\p{N}]+/gu, " ").trim().slice(0, 60) || "Book"} review.png`;
  const say = (text) => { status.textContent = text; status.hidden = !text; };
  // After asking about a review that was just saved, this leads back.
  const finish = () => {
    const back = card.querySelector(".not-now");
    if (back) back.textContent = "Done";
  };
  keep.addEventListener("click", finish);
  let file = null;
  let cover;
  const show = async () => {
    send.disabled = copy.disabled = true;
    const blob = await draw(cover);
    if (!blob) return say("The picture couldn’t be drawn on this device.");
    file = new File([blob], filename, { type: "image/png" });
    if (picture.src) URL.revokeObjectURL(picture.src);
    picture.src = keep.href = URL.createObjectURL(blob);
    keep.download = filename;
    send.hidden = !navigator.canShare?.({ files: [file] });
    // Sharing and copying need a secure (https) address. Saving always works.
    copy.hidden = !(window.ClipboardItem && navigator.clipboard?.write);
    keep.classList.toggle("main", send.hidden);
    picture.hidden = card.querySelector(".send").hidden = false;
    send.disabled = copy.disabled = false;
    say("");
  };

  send.addEventListener("click", async () => {
    try {
      await navigator.share({ files: [file] });
      if (card.dataset.back) location.assign(card.dataset.back);
    } catch (error) {
      if (error.name !== "AbortError") say("Sharing didn’t work. Save the picture and send it from there.");
    }
  });
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": file })]);
      say("Copied. Paste it into your message.");
      finish();
    } catch { say("Copying didn’t work. Save the picture instead."); }
  });
  include?.addEventListener("change", show);

  const everything = title + authors + review;
  Promise.all([
    loadCover(),
    ...[400, 600].map((weight) => document.fonts.load(`${weight} 40px Literata`, everything).catch(() => null)),
  ]).then(([image]) => { cover = image; return show(); })
    .catch(() => say("The picture couldn’t be drawn on this device."));
}
