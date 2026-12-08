// Прочитать полосы и выдать по каждой профиль прозрачности, столбец за
// столбцом. Больше он ничего не делает: вся геометрия — в питоне
// (`scripts/stripmeasure.py`), и проверяется она без картинок вовсе.
//
// **Почему браузер.** Pillow в этом окружении сломан (`_imaging` не
// импортируется), а писать разборщик PNG руками ради альфы — это сто
// строк, которые однажды встретят чересстрочную картинку и соврут.
// Chromium декодирует всё, что рисует художник, и делает это быстро.
//
// Выдача — по строке JSON на полосу:
//
//   {"file":"...","width":2172,"height":724,
//    "top":[...],"bot":[...],"ink":[...],"feet":[...]}
//
// `top`/`bot` — первая и последняя непрозрачные точки столбца (−1,
// если столбец пуст), `ink` — сколько в нём непрозрачных точек,
// `feet` — сколько их в нижней полосе кадра. По `feet` считают опору:
// подошвы широкие, а кончик клинка узкий, и спутать их нельзя.

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

// Ниже какой прозрачности точка считается пустой. Не ноль: у
// нарисованного силуэта края размыты, и единичные полупрозрачные
// точки по краю — это не фигура, а её тень на границе кадра
const ALPHA_FLOOR = 16;

// Какую часть кадра снизу считать «подошвами». Десятой доли хватает:
// выше неё начинаются голени, и широкой опорой они уже не читаются
const FEET_SHARE = 0.1;

async function profile(page, file) {
  const raw = fs.readFileSync(file).toString("base64");
  const body = await page.evaluate(
    async ([data, floor, share]) => {
      const image = new Image();
      await new Promise((ok, bad) => {
        image.onload = ok;
        image.onerror = () => bad(new Error("картинка не читается"));
        image.src = "data:image/png;base64," + data;
      });
      const width = image.naturalWidth;
      const height = image.naturalHeight;
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(image, 0, 0);
      const pixels = ctx.getImageData(0, 0, width, height).data;

      const top = new Array(width).fill(-1);
      const bot = new Array(width).fill(-1);
      const ink = new Array(width).fill(0);
      const feet = new Array(width).fill(0);
      const soleFrom = Math.floor(height * (1 - share));
      for (let y = 0; y < height; y += 1) {
        const row = y * width * 4;
        for (let x = 0; x < width; x += 1) {
          if (pixels[row + x * 4 + 3] < floor) continue;
          if (top[x] < 0) top[x] = y;
          bot[x] = y;
          ink[x] += 1;
          if (y >= soleFrom) feet[x] += 1;
        }
      }
      return { width, height, top, bot, ink, feet };
    },
    [raw, ALPHA_FLOOR, FEET_SHARE],
  );
  return { file: path.basename(file), ...body };
}

async function main() {
  const files = process.argv.slice(2);
  if (!files.length) {
    process.stderr.write("нечего мерить: передай пути к полосам\n");
    return 2;
  }
  const browser = await chromium.launch();
  const page = await browser.newPage();
  try {
    for (const file of files) {
      const body = await profile(page, file);
      process.stdout.write(JSON.stringify(body) + "\n");
    }
  } finally {
    await browser.close();
  }
  return 0;
}

main().then(
  (code) => process.exit(code),
  (error) => {
    process.stderr.write(String((error && error.message) || error) + "\n");
    process.exit(1);
  },
);
