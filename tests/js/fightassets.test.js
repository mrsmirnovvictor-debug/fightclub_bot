// Проверки загрузчика графики сцены. Запускаются из pytest
// (`tests/test_fightscene.py`) настоящим node.
//
// Манифесты берутся настоящие, из статики приложения: загрузчик должен
// работать на том, что реально опубликовано, а не на выдумке. А вот
// сеть подменена — картинки здесь не нужны, нужен порядок и учёт.

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const root = path.join(__dirname, "..", "..");
const source = fs.readFileSync(
  path.join(root, "bot", "webapp", "static", "fightassets.js"),
  "utf8",
);
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(source, sandbox);
const fightAssets = sandbox.fightAssets;

const STATIC = path.join(root, "bot", "webapp", "static", "fight");
const BASE = "https://example.test/combat/2026-11-12-v1/";

let failed = 0;

function check(what, how) {
  return Promise.resolve()
    .then(how)
    .then(
      () => console.log("  ок   " + what),
      (error) => {
        failed += 1;
        console.log("  ПАЛО " + what + ": " + error.message);
      },
    );
}

function ok(truth, why) {
  if (!truth) throw new Error(why || "ожидалось истинное");
}

function same(got, want, why) {
  if (got !== want) {
    throw new Error((why || "не совпало") + ": " + got + " вместо " + want);
  }
}

// Пропустить ход событий: заказы загрузчик делает сразу, а разбирать
// их очередь микрозадач будет уже после
function pause() {
  return new Promise((done) => setTimeout(done, 0));
}

// Сеть на стенде: json читаем с диска, картинки считаем.
// `broken` — что не приедет никогда, `flaky` — что не приедет с первого
// раза: публичный домен бакета душит частые запросы, и сцена обязана
// переживать это, а не оставлять ряд стойкой на весь бой. `held` —
// что висит в пути, пока стенд не отпустит: так видно, что заказано
// раньше, а что ждёт своей волны
function stand(over) {
  const asked = [];
  const broken = (over || {}).broken || [];
  const flaky = (over || {}).flaky || [];
  const held = (over || {}).held || [];
  const holding = [];
  const stumbled = new Set();
  return {
    asked,
    release() {
      while (holding.length) {
        holding.pop()();
      }
    },
    assets: fightAssets({
      base: BASE,
      statics: "static/fight/",
      fetchJson(url) {
        const file = url.replace("static/fight/", "");
        return Promise.resolve(
          JSON.parse(fs.readFileSync(path.join(STATIC, file), "utf8")),
        );
      },
      loadImage(url) {
        asked.push(url);
        if (broken.some((one) => url.indexOf(one) >= 0)) {
          return Promise.reject(new Error("не приехала картинка"));
        }
        if (flaky.some((one) => url.indexOf(one) >= 0) && !stumbled.has(url)) {
          stumbled.add(url);
          return Promise.reject(new Error("не приехала картинка"));
        }
        if (held.some((one) => url.indexOf(one) >= 0)) {
          return new Promise((done) => {
            holding.push(() => done({ url: url }));
          });
        }
        return Promise.resolve({ url: url });
      },
    }),
  };
}

const run = [];

console.log("загрузчик графики сцены:");

run.push(
  check("на бой берутся только образы участников, а не все четыре", async () => {
    const it = stand();
    await it.assets.open(["warrior", "tank"]);
    await it.assets.prepare();
    ok(
      it.asked.every((url) => !/trickster|assassin/.test(url)),
      "в бою их нет — и грузить их нечего",
    );
    same(it.assets.lines().join(","), "warrior,tank");
  }),
);

run.push(
  check("третью линию на один бой не берут", async () => {
    const it = stand();
    let said = "";
    await it.assets.open(["warrior", "tank", "assassin"]).catch((error) => {
      said = error.message;
    });
    ok(said.indexOf("не больше") >= 0, "отказ назван прямо: " + said);
  }),
);

run.push(
  check("критический путь грузится раньше уворотов", async () => {
    const it = stand();
    await it.assets.open(["warrior", "assassin"]);
    await it.assets.prepare();
    ok(
      it.asked.every((url) => url.indexOf("dodge") < 0),
      "уворотов в критическом пути нет",
    );
    ok(it.asked.some((url) => url.indexOf("move") >= 0), "стойка есть");
    ok(it.asked.some((url) => url.indexOf("background") >= 0), "фон есть");
    const before = it.asked.length;
    await it.assets.finish();
    ok(it.asked.length > before, "увороты догрузились потом");
    ok(it.asked.some((url) => url.indexOf("dodge") >= 0));
  }),
);

run.push(
  check("вооружённый выходит на одной стойке, остальные полосы догоняют", async () => {
    // У вооружённой линии на каждый ряд своя полоса 2172×724, и
    // рядов пятнадцать. Положи их все на критический путь — и игрок
    // ждёт перед прелоадером дюжину полос вместо одной, а любая не
    // приехавшая уносит с собой весь бой
    const it = stand();
    await it.assets.open(["warrior-axe-two", "warrior"]);
    await it.assets.prepare();
    const book = JSON.parse(fs.readFileSync(
      path.join(STATIC, "warrior-axe-two", "manifest.json"), "utf8",
    ));
    const stripUrls = new Set(Object.values(book.sets).flatMap((set) => set.urls));
    const isArmedStrip = (url) => stripUrls.has(url.split("?")[0]);
    const armed = it.asked.filter(isArmedStrip);
    same(armed.length, 1, "полоса одна: " + armed.join(" "));
    ok(armed[0].indexOf("idle-strip") >= 0, "и это стойка: " + armed[0]);
    same(it.assets.progress(), 1, "сцену можно открывать");
    await it.assets.finish();
    const after = it.asked.filter(isArmedStrip);
    same(after.length, 15, "остальные догнали: " + after.length);
  }),
);

run.push(
  check("размен не играется, пока его полосы в пути", async () => {
    // Полосы вооружённой линии догоняют при уже открытой сцене, а
    // первый размен приходит сразу за гонгом. Проиграй его в эту
    // секунду — и замах пройдёт стойкой, то есть не покажется вовсе:
    // бойцы сходятся, удара нет. Так и выглядел баг, и поэтому
    // карточка держит ход в очереди, пока загрузчик не скажет «есть»
    const it = stand();
    await it.assets.open(["warrior-axe-two", "warrior"]);
    await it.assets.prepare();
    ok(it.assets.ready(), "сцену открывать можно: стойка приехала");
    ok(!it.assets.roundReady(), "а играть размен ещё нечем");
    await it.assets.finish();
    ok(it.assets.roundReady(), "полосы приехали — ход можно играть");
  }),
);

run.push(
  check("кулачный размен готов с самого открытия сцены", async () => {
    // У кулачной линии размен — четыре атласа, в каждом все пять зон
    // разом, и все они на критическом пути. Ждать ей нечего — и
    // задерживать её ход не за что
    const it = stand();
    await it.assets.open(["warrior", "tank"]);
    ok(!it.assets.roundReady(), "до загрузки рисовать нечем");
    await it.assets.prepare();
    ok(it.assets.roundReady(), "а после прелоадера размен уже рисуется");
  }),
);

run.push(
  check("полоса, не приехавшая совсем, не держит ход навсегда", async () => {
    // Иначе один битый адрес останавливал бы бой: ход ждал бы полосы,
    // которой нет. Попытка была и не удалась — ряд покажется стойкой,
    // а бой пойдёт дальше
    const it = stand({ broken: ["attack-head-chest"] });
    await it.assets.open(["warrior-axe-two"]);
    await it.assets.prepare();
    await it.assets.finish().catch(() => {});
    ok(it.assets.roundReady(), "ход играется, у ряда остаётся стойка");
  }),
);

run.push(
  check("увороты заказываются только после полос размена", async () => {
    // Браузер тянет заказанное разом, деля канал на всех: закажи
    // тридцать полос вместе — и та, которой ждёт первый удар, приедет
    // вместе с уворотами, которые понадобятся много позже. А ход всё
    // это время стоит и ждёт её.
    //
    // Поэтому проверяем не порядок в списке — он сам собой верный, —
    // а что вторая волна вообще не тронулась, пока первая в пути:
    // держим одну полосу размена и смотрим, заказан ли уворот
    const it = stand({ held: ["hit-head-chest"] });
    await it.assets.open(["warrior-axe-two"]);
    await it.assets.prepare();
    const done = it.assets.finish();
    await pause();
    ok(
      it.asked.some((url) => url.indexOf("attack-head-chest") >= 0),
      "полосы размена заказаны",
    );
    ok(
      it.asked.every((url) => url.indexOf("dodge") < 0),
      "а уворотов ещё нет: канал занят разменом",
    );
    it.release();
    await done;
    ok(it.asked.some((url) => url.indexOf("dodge") >= 0), "и вот они приехали");
  }),
);

run.push(
  check("не приехавшая полоса ряда не роняет бой", async () => {
    // Безоружный противник остаётся на сцене, даже если полоса замаха
    // не приехала: этот ряд покажется стойкой. Падать тут нельзя —
    // падение возвращает табло вместо боя
    const it = stand({ broken: ["attack-head-chest"] });
    await it.assets.open(["warrior-axe-two", "warrior"]);
    let said = "";
    await it.assets.prepare().catch((error) => {
      said = error.message;
    });
    same(said, "", "критический путь не споткнулся");
    ok(it.assets.ready(), "сцена открывается");
  }),
);

run.push(
  check("споткнувшаяся полоса заказывается ещё раз", async () => {
    // Полос у вооружённой линии пятнадцать, и едут они с публичного
    // домена бакета, который душит частые запросы. Не повтори
    // загрузчик попытку — ряд стоял бы стойкой весь бой, хотя полоса
    // лежит на месте и отдаётся со второго раза
    const it = stand({ flaky: ["attack-head-chest"] });
    await it.assets.open(["warrior-axe-two"]);
    await it.assets.prepare();
    let said = "";
    await it.assets.finish().catch((error) => {
      said = error.message;
    });
    same(said, "", "со второго раза приехала");
    ok(it.assets.atlas("warrior-axe-two", "attack", 0), "и легла в кэш");
  }),
);

run.push(
  check("прелоадер доходит до единицы ровно по критическому пути", async () => {
    const it = stand();
    await it.assets.open(["warrior", "tank"]);
    same(it.assets.progress(), 0, "до загрузки ничего не готово");
    ok(!it.assets.ready());
    await it.assets.prepare();
    same(it.assets.progress(), 1, "фон и по четыре набора на двоих");
    ok(it.assets.ready(), "сцену можно открывать");
  }),
);

run.push(
  check("один адрес качается один раз", async () => {
    const it = stand();
    await it.assets.open(["warrior", "warrior"]);
    await it.assets.prepare();
    await it.assets.prepare();
    const unique = new Set(it.asked);
    same(it.asked.length, unique.size, "повторных запросов нет");
    same(it.assets.loaded(), unique.size);
  }),
);

run.push(
  check("упавшая картинка не кэшируется и повтор качает заново", async () => {
    const it = stand({ broken: ["hit.webp"] });
    let said = "";
    await it.assets.open(["warrior"]);
    await it.assets.prepare().catch((error) => {
      said = error.message;
    });
    ok(said.length > 0, "о неудаче сказано, а не проглочено");
    const before = it.asked.filter((url) => url.indexOf("hit.webp") >= 0).length;
    await it.assets.prepare().catch(() => {});
    const after = it.asked.filter((url) => url.indexOf("hit.webp") >= 0).length;
    ok(after > before, "по кнопке «ещё раз» загрузка пошла заново");
  }),
);

run.push(
  check("кадр берётся из манифеста со своим размером и якорем", async () => {
    const it = stand();
    await it.assets.open(["warrior"]);
    const frame = it.assets.frame("warrior", "attack", 0, 0);
    ok(frame, "кадр нашёлся");
    ok(frame.rect.w > 0 && frame.rect.h > 0, "прямоугольник в атласе");
    ok(frame.drawSize.w > 0 && frame.drawSize.h > 0, "логический размер свой");
    ok(frame.drawSize.w !== frame.rect.w, "и он не равен обрезанному");
    ok(frame.pivot.y > 0, "якорь на полу");
    same(it.assets.frame("warrior", "attack", 9, 9), null, "чего нет — того нет");
  }),
);

run.push(
  check("ряд находится по зоне, а не по номеру наугад", async () => {
    const it = stand();
    await it.assets.open(["warrior"]);
    same(it.assets.row("warrior", "attack", "head"), 0);
    same(it.assets.row("warrior", "attack", "legs"), 4);
    same(it.assets.row("warrior", "move", "ko"), 2);
    same(it.assets.row("warrior", "attack", "waist"), -1, "такой зоны нет");
  }),
);

run.push(
  check("тайминги берутся у манифеста, а не из кода сцены", async () => {
    const it = stand();
    await it.assets.open(["warrior"]);
    same(it.assets.timing("warrior", "attack"), 380);
    same(it.assets.timing("warrior", "hitReaction"), 540);
    same(it.assets.timing("warrior", "breakHold"), 180);
    same(it.assets.timing("warrior", "ko"), 950);
  }),
);

run.push(
  check("адрес атласа складывается из базы, а не из baseUrl манифеста", async () => {
    // Берём воина нарочно: в его манифесте лежит `baseUrl` с адресом
    // бакета. Читать его нельзя — все адреса картинок в игре живут в
    // одном месте, `bot.game.art`, и версию бакета меняют там. Начни
    // загрузчик слушать манифест, и один боец грузился бы из старой
    // версии, а остальные из новой
    const it = stand();
    const book = JSON.parse(
      fs.readFileSync(path.join(STATIC, "warrior", "manifest.json"), "utf8"),
    );
    ok(book.baseUrl, "в манифесте воина baseUrl есть — иначе проверка пустая");
    await it.assets.open(["warrior"]);
    await it.assets.prepare();
    ok(
      it.asked.some((url) =>
        url.indexOf(BASE + "runtime/warrior/attack.webp?v=") === 0),
      "адрес собран по правилу: " + it.asked.join(" "),
    );
    ok(
      it.asked.every((url) => url.indexOf(book.baseUrl) < 0),
      "и ни один адрес не взят из манифеста",
    );
  }),
);

run.push(
  check("без участников сцену не открывают", async () => {
    const it = stand();
    let said = "";
    await it.assets.open([]).catch((error) => {
      said = error.message;
    });
    ok(said.length > 0, "отказ, а не пустая сцена");
  }),
);

run.push(
  check("перерисовали бойца — сменился и адрес его картинок", async () => {
    // Худшее из возможного — старая картинка, разобранная по новым
    // координатам: боец не исчезает, а едет кусками, и причину в этом
    // не угадать. Поэтому адрес подписан отпечатком манифеста
    const first = stand();
    await first.assets.open(["warrior"]);
    await first.assets.prepare();

    const second = stand();
    second.assets = fightAssets({
      base: BASE,
      statics: "static/fight/",
      fetchJson(url) {
        const file = url.replace("static/fight/", "").split("?")[0];
        const book = JSON.parse(
          fs.readFileSync(path.join(STATIC, file), "utf8"),
        );
        // Перерисовали: та же картинка, другая разбивка
        if (book.sets) {
          book.sets.attack.frames[0].rect.x += 7;
        }
        return Promise.resolve(book);
      },
      loadImage(url) {
        second.asked.push(url);
        return Promise.resolve({ url: url });
      },
    });
    await second.assets.open(["warrior"]);
    await second.assets.prepare();

    const was = first.asked.find((url) => url.indexOf("attack.webp") >= 0);
    const now = second.asked.find((url) => url.indexOf("attack.webp") >= 0);
    ok(was && now, "атлас запрошен в обоих случаях");
    ok(was !== now, "адрес сменился: " + was + " и " + now);
    same(was.split("?")[0], now.split("?")[0], "сам путь прежний");
  }),
);

run.push(
  check("не трогали манифест — адрес прежний", async () => {
    const one = stand();
    const two = stand();
    await one.assets.open(["tank"]);
    await one.assets.prepare();
    await two.assets.open(["tank"]);
    await two.assets.prepare();
    same(
      one.asked.find((url) => url.indexOf("attack.webp") >= 0),
      two.asked.find((url) => url.indexOf("attack.webp") >= 0),
      "подпись не скачет сама по себе",
    );
  }),
);

Promise.all(run).then(() => {
  if (failed) {
    console.log("пало проверок: " + failed);
    process.exit(1);
  }
  console.log("все проверки прошли");
});
