"use strict";

const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;

const el = (id) => document.getElementById(id);

// Экран загрузки держим не меньше четырёх секунд. На быстрой связи
// карточка приезжает за сотню миллисекунд, и картина успевала только
// моргнуть — со стороны это выглядело сбоем вёрстки, а не заставкой.
// Снизу четыре секунды, сверху — сколько понадобится серверу.
//
// Порог снимается снаружи: браузерных проверок пять сотен, и ждать
// заставку в каждой — это лишние четверть часа на прогон. В Телеграме
// это окно никто не задаёт, так что порог там всегда свой.
const LOADER_LEAST =
  typeof window.LOADER_LEAST_MS === "number" ? window.LOADER_LEAST_MS : 4000;
// Сколько длится угасание заставки. Снимается оттуда же, откуда порог:
// проверкам ждать эти доли секунды пятьсот раз незачем
const LOADER_FADE =
  typeof window.LOADER_FADE_MS === "number" ? window.LOADER_FADE_MS : 320;
const loaderSince = Date.now();

// Заставка проходит четыре состояния, и каждое из них однократно:
// «висит» → «ждёт порога» → «угасает» → «ушла». Прятать её зовут из
// каждой отрисовки карточки, а карточка перерисовывается после любого
// действия — без этой памяти угасание запускалось бы заново поверх
// самого себя
let loaderStep = "shown";

// Что показать, когда заставка уйдёт. Окно награды за вход всплывало
// поверх неё: карточка приезжала за сотню миллисекунд, окно открывалось
// сразу, а заставка висела свои четыре секунды — и поверх неё лежало
// предложение забрать награду у игры, которая ещё не началась
const afterLoaderWaits = [];

// Запуск сорвался: карточку не отдали или подпись не сошлась. Всё, что
// ждало конца заставки, отменяется — окна поверх ошибки быть не должно
let launchBroken = false;

/** Сделать это, когда заставка уйдёт. Уже ушла — сделать сразу. */
function afterLoader(fn) {
  if (launchBroken) return;
  if (loaderStep === "gone") {
    fn();
    return;
  }
  afterLoaderWaits.push(fn);
}

function hideLoader() {
  if (loaderStep !== "shown") return;
  const left = LOADER_LEAST - (Date.now() - loaderSince);
  if (left > 0) {
    loaderStep = "waiting";
    setTimeout(() => {
      loaderStep = "shown";
      hideLoader();
    }, left);
    return;
  }
  const box = el("loader");
  if (!box) {
    loaderIsGone();
    return;
  }
  loaderStep = "going";
  // Угасание, а не щелчок: окно награды, появляющееся ровно в тот миг,
  // когда заставка пропадает рывком, читается как сбой вёрстки
  box.style.transitionDuration = LOADER_FADE + "ms";
  box.classList.add("gone");
  // Ждём таймером, а не событием перехода: `transitionend` не придёт,
  // если вкладку свернули или перехода не случилось вовсе, и очередь
  // осталась бы висеть молча
  setTimeout(() => {
    box.classList.add("hidden");
    loaderIsGone();
  }, LOADER_FADE);
}

function loaderIsGone() {
  loaderStep = "gone";
  while (afterLoaderWaits.length) {
    const fn = afterLoaderWaits.shift();
    if (launchBroken) continue;
    try {
      fn();
    } catch (error) {  // pragma: no cover - падение в очереди не наше дело
      reportOops(error, "loader");
    }
  }
}

// Падения мини-аппа не видно ниоткуда: консоль вебвью Telegram не
// показывает, а на телефоне её не открыть — со стороны карточка просто
// «не работает», и в логах сервера при этом чисто. Поэтому свою ошибку
// клиент относит на сервер сам. Больше трёх за сеанс не носим: если
// сломался цикл отрисовки, отчёты пойдут потоком и зальют журнал.
let oopsLeft = 3;

function reportOops(error, screen) {
  if (oopsLeft <= 0) return;
  oopsLeft -= 1;
  try {
    fetch("api/oops", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify({
        message: (error && error.message) || String(error),
        stack: (error && error.stack) || "",
        screen: screen || (typeof lastTab === "string" ? lastTab : "?"),
        agent: navigator.userAgent,
      }),
      keepalive: true,
    }).catch(() => {});
  } catch (ignored) {
    // Отчёт об ошибке не имеет права уронить страницу второй раз
  }
}

// Ошибка из чужого скрипта приходит без подробностей. `telegram-web-app.js`
// лежит на telegram.org, и браузер по правилу одного источника прячет и
// текст, и стек, оставляя одно «Script error.». Записать такую ошибку как
// есть нельзя: `new Error` строит стек по месту вызова, то есть по нашему
// же обработчику, и в журнале выходит, будто карточка падает в строке,
// где она только слушает. Поэтому место берём из самого события — там
// адрес, строка и столбец настоящего виновника, — а пустой стек честнее
// подложного.
function crashOf(event) {
  if (event.error) return event.error;
  const where = event.filename
    ? event.filename + ":" + event.lineno + ":" + event.colno
    : "источник скрыт правилом одного источника";
  const crash = new Error(
    (event.message || "ошибка без текста") + " — " + where
  );
  crash.stack = "";
  return crash;
}

window.addEventListener("error", (event) => {
  reportOops(crashOf(event), null);
});
window.addEventListener("unhandledrejection", (event) => {
  reportOops(event.reason, null);
});
const numberFormat = new Intl.NumberFormat("ru-RU");
const num = (value) => numberFormat.format(value);

function share(combat, name, label, text, hero) {
  // Строка процента: если потолок срезал лишнее, так и говорим. Иначе
  // «+100% уворота с вещей» и «60%» в строке выглядят как ошибка счёта.
  const cap = (combat.caps || {})[name];
  // Потолок в 100% — это снятый потолок: писать о нём нечего
  const limited = Boolean(cap) && cap.cap < 100;
  const value = text || combat[name] + "%";
  // Срезанный потолком процент красим золотом, а не подписываем: подпись
  // ломала строку, а объяснение всё равно живёт в подсказке
  const mark = limited && cap.capped ? "capped" : "";
  // `hero` — строка стоит в коробке раздела бойца, а не в общем списке
  // `.rows`: там своя ширина и своё начертание цифр
  const line = hero ? heroLine(label, value, mark) : row(label, value, mark);
  if (cap) {
    const sum = label + ": своё " + cap.own + "% + вещи " + cap.gear + "%";
    line.title = !limited
      ? sum + " (потолков сейчас нет)"
      : cap.capped
        ? sum + " = " + cap.raw + "%, но выше " + cap.cap + "% не растёт"
        : sum + " (потолок " + cap.cap + "%)";
  }
  return line;
}

/** Шкала опыта: уровень слева, дорожка с засечками, числа под ней.

    Четыре строки — «Опыт», «Уровень», «До уровня», «До апгрейда» — говорили
    то же самое, но вразнобой: сколько пройдено, понимал только тот, кто
    делил одно число на другое в уме. Шкала показывает это одним взглядом,
    а числа остаются там же, под ней.

    Засечки приходят с сервера (`progress.ups`): пороги апгрейдов считает
    та же лестница, по которой начисляются очки, и второго места, где они
    живут, быть не должно. Четвёртый апгрейд — это сам уровень, и стоит он
    отдельным знаком в конце дорожки. */
function experienceBar(card) {
  const data = card.progress;
  const box = document.createElement("section");
  box.className = "xp" + (data.capped ? " capped" : "");

  const level = document.createElement("div");
  level.className = "xp-level";
  const number = document.createElement("div");
  number.className = "xp-level-number";
  number.textContent = card.level;
  const word = document.createElement("div");
  word.className = "xp-level-word";
  word.textContent = "УРОВЕНЬ";
  level.append(number, word);
  box.appendChild(level);

  const main = document.createElement("div");
  main.className = "xp-main";

  const head = document.createElement("div");
  head.className = "xp-head";
  const left = document.createElement("span");
  left.textContent = "ОПЫТ";
  const rule = document.createElement("i");
  const right = document.createElement("span");
  // Апгрейды считают только живому игроку: у городских их нет вовсе, и
  // счёт «0 / 3» обещал бы им очки, которых никто не возьмёт
  right.textContent = data.capped
    ? "ПОТОЛОК"
    : data.ups_matter
      ? "АПГРЕЙДЫ " + data.micro_ups + " / " + (data.ups_per_level - 1)
      : "";
  head.append(left, rule, right);
  main.appendChild(head);

  // Дорожка: залито ровно столько, сколько пройдено на этом уровне. На
  // потолке заливаем целиком — дальше идти некуда
  const scale = document.createElement("div");
  scale.className = "xp-scale";
  const track = document.createElement("div");
  track.className = "xp-track";
  const fill = document.createElement("div");
  fill.className = "xp-fill";
  const done = data.capped
    ? 1
    : Math.max(0, Math.min(1, data.exp / Math.max(1, data.exp_needed)));
  fill.style.width = (done * 100).toFixed(2) + "%";
  track.appendChild(fill);
  scale.appendChild(track);

  (data.ups || []).forEach((up) => {
    scale.appendChild(
      experienceMark({
        at: up.at,
        of: data.exp_needed,
        badge: up.number,
        taken: up.taken,
        kind: "up",
      })
    );
  });
  if (!data.capped) {
    scale.appendChild(
      experienceMark({
        at: data.exp_needed,
        of: data.exp_needed,
        badge: data.next_level,
        taken: false,
        kind: "level",
      })
    );
  }
  main.appendChild(scale);

  const total = document.createElement("div");
  total.className = "xp-total";
  total.textContent = data.capped
    ? num(data.total_exp) + " XP"
    : num(data.exp) + " / " + num(data.exp_needed) + " XP";
  main.appendChild(total);

  const next = document.createElement("div");
  next.className = "xp-next";
  next.textContent = data.capped
    ? "Потолок: выше " + data.max_level + " уровня в клубе не растут"
    : data.ups_matter
      ? "До следующего апгрейда: " + num(data.exp_to_next_up) + "\u00a0XP"
      : "До следующего уровня: "
        + num(Math.max(0, data.exp_needed - data.exp)) + "\u00a0XP";
  main.appendChild(next);

  box.appendChild(main);
  return box;
}

/** Одна засечка на дорожке: флажок с номером, ромб и число под ним. */
function experienceMark(mark) {
  const at = Math.max(0, Math.min(1, mark.at / Math.max(1, mark.of)));
  const box = document.createElement("div");
  box.className =
    "xp-mark xp-mark-" + mark.kind + (mark.taken ? " taken" : "");
  box.style.left = (at * 100).toFixed(2) + "%";

  if (mark.kind === "up") {
    const flag = document.createElement("span");
    flag.className = "xp-flag";
    flag.textContent = mark.badge;
    box.appendChild(flag);
  }

  const gem = document.createElement("span");
  gem.className = "xp-gem";
  // У взятого апгрейда на ромбе галочка, у уровня — его номер, у ещё не
  // взятого — ничего: пустой ромб и есть «сюда ещё идти»
  const face = document.createElement("i");
  face.textContent = mark.kind === "level" ? mark.badge : mark.taken ? "✓" : "";
  gem.appendChild(face);
  box.appendChild(gem);

  const at_text = document.createElement("span");
  at_text.className = "xp-at";
  at_text.textContent = num(mark.at);
  box.appendChild(at_text);
  return box;
}

function row(label, value, extraClass) {
  const li = document.createElement("li");
  const left = document.createElement("span");
  left.className = "label";
  left.textContent = label;
  const right = document.createElement("span");
  right.className = "value" + (extraClass ? " " + extraClass : "");
  if (value instanceof Node) {
    right.appendChild(value);
  } else {
    right.textContent = value;
  }
  li.append(left, right);
  return li;
}

/** Строка показателя в коробке раздела: подпись слева, число справа.
 *
 * Не `row()`: у того подпись и значение живут в списке `.rows`, общем
 * на весь апп, и ширина у него своя. Здесь строка стоит в столбце
 * коробки, подпись жмётся многоточием, а число остаётся целым — оно и
 * есть то, ради чего строку читают.
 */
function heroLine(label, value, extraClass) {
  const box = document.createElement("div");
  box.className = "hero-line";

  const name = document.createElement("span");
  name.className = "hero-line-name";
  name.textContent = label;

  const said = document.createElement("span");
  said.className = "hero-line-value" + (extraClass ? " " + extraClass : "");
  if (value instanceof Node) {
    said.appendChild(value);
  } else {
    said.textContent = value;
  }

  box.append(name, said);
  return box;
}

function statValue(stat) {
  const box = document.createElement("span");
  box.textContent = num(stat.total);
  if (stat.bonus) {
    const bonus = document.createElement("span");
    bonus.className = "bonus";
    bonus.textContent = ` (${stat.base} + ${stat.bonus})`;
    box.appendChild(bonus);
  }
  // Потеря от травмы — красным и отдельным числом: «Проворство -5 (-10)».
  // В общую прибавку её не складываем, иначе видно только итог, а он и
  // сам по себе бывает отрицательным
  if (stat.loss) {
    box.classList.add("hurt");
    const loss = document.createElement("span");
    loss.className = "loss";
    loss.textContent = ` (${stat.loss})`;
    box.appendChild(loss);
  }
  return box;
}

// Вибрация — украшение, и вести себя она должна как украшение.
//
// Телефон её умеет, настольный клиент — не всегда. Объект `HapticFeedback` в
// SDK есть всегда, поэтому проверка «а есть ли он» проходила, а сам вызов на
// старом клиенте бросал WebAppMethodUnsupported. Бросок случался до `try`, и
// флаг «занято» у хода оставался поднятым навсегда: удары после этого
// переставали нажиматься молча, без единого слова на экране.
function haptic(run) {
  try {
    if (tg && tg.HapticFeedback) run(tg.HapticFeedback);
  } catch (error) {
    // Не завибрировало — и ладно. Ход от этого срываться не должен
  }
}

function popup(title, message) {
  if (tg && tg.showPopup) {
    tg.showPopup({ title, message, buttons: [{ type: "close" }] });
  } else {
    alert(title + "\n\n" + message);
  }
}

function confirmAction(question) {
  // Спрашиваем силами Telegram, а без него — обычным confirm
  return new Promise((resolve) => {
    if (tg && tg.showConfirm) {
      tg.showConfirm(question, (ok) => resolve(Boolean(ok)));
    } else {
      resolve(window.confirm(question));
    }
  });
}

function askConfirm(title, message, yes) {
  // То же согласие, но с нашими подписями на кнопках: «Подтвердить» и
  // «Отмена». Telegram умеет их называть, браузер — нет, поэтому вне
  // Telegram спрашиваем обычным окном тем же текстом.
  return new Promise((resolve) => {
    if (tg && tg.showPopup) {
      tg.showPopup(
        {
          title: title,
          message: message,
          buttons: [
            { id: "yes", type: "default", text: yes || "Подтвердить" },
            { id: "no", type: "cancel", text: "Отмена" },
          ],
        },
        (id) => resolve(id === "yes")
      );
    } else {
      resolve(window.confirm(title + "\n\n" + message));
    }
  });
}

function picture(src, alt, fallback, onFail) {
  // Картинка со значком на случай, если файл не доехал
  const img = document.createElement("img");
  img.src = src;
  img.alt = alt;
  // Картинок в лавке полсотни, и каждая тяжёлая: тянем по мере прокрутки
  img.loading = "lazy";
  img.decoding = "async";
  img.addEventListener("error", () => {
    img.replaceWith(document.createTextNode(fallback));
    if (onFail) onFail();
  });
  return img;
}

// ---------- износ ----------
//
// Вещь рассыпается молча: запас прочности кончился — и её нет. Чтобы это
// не случалось «вдруг», последние пункты запаса вещь говорит о себе сама,
// и одинаково везде: в рюкзаке, в кукле и в мастерской.
//
// Три — не круглое число, а расстояние: столько боёв у бойца есть, чтобы
// дойти до мастерской и не остаться без вещи.
const WEAR_WARN = 3;

function wearLeft(item) {
  // Сколько пунктов запаса осталось. Ноль — вещи уже нет
  return (item.max_wear || 0) - (item.wear || 0);
}

function wearState(item) {
  // "" — беспокоиться не о чем, "worn" — вещь потрёпана, "aging" —
  // просится в починку, "dying" — последний бой
  if (!item || !item.max_wear) return "";
  if (item.kind === "pass") return "";  // пропуск не ветшает, а отрабатывает
  const left = wearLeft(item);
  if (left <= 1) return "dying";
  if (left <= WEAR_WARN) return "aging";
  return item.wear ? "worn" : "";
}

function fightWord(count) {
  // 1 бой, 2–4 боя, 5 и больше — боёв
  const last = count % 10;
  const pair = count % 100;
  if (pair >= 11 && pair <= 14) return "боёв";
  if (last === 1) return "бой";
  if (last >= 2 && last <= 4) return "боя";
  return "боёв";
}

function wearNote(item) {
  // Что приписать к «Износ: 18/20». Пусто — ничего, запас велик
  const state = wearState(item);
  const left = wearLeft(item);
  if (state === "dying") return " — ещё один бой, и рассыплется";
  if (state === "aging") return " — в запасе " + left + " " + fightWord(left);
  return "";
}

function wearRow(item) {
  // Строка износа: одна на весь клуб, чтобы «ещё один бой» и цвет не
  // разошлись между рюкзаком, мастерской и куклой
  const box = document.createElement("div");
  const state = wearState(item);
  box.className = "thing-wear" + (state ? " " + state : "");
  box.textContent = "🔧 Износ: " + item.wear_text;
  if (item.kind === "pass") box.textContent += " — хватает на один рейд";
  else box.textContent += wearNote(item);
  return box;
}

function slotPicture(item, placeholder) {
  if (item && item.image) {
    return picture(item.image, item.title, item.icon);
  }
  return document.createTextNode(item ? item.icon : placeholder);
}

function emptySlotPicture(slot, box) {
  // Тень того, что сюда надевается
  if (!slot.placeholder_image) {
    box.classList.add("no-art");
    return document.createTextNode(slot.placeholder);
  }
  // Не загрузилась подложка — гасим слот по-старому и показываем значок
  return picture(slot.placeholder_image, slot.title, slot.placeholder, () =>
    box.classList.add("no-art")
  );
}

function wornLine(item, slotTitle) {
  const parts = [item.title + " — " + slotTitle];
  if (item.mod && item.mod.star) {
    parts.push(item.mod.star + " " + item.mod.title + ": " + item.mod.gain);
  }
  if (item.bonus) parts.push(item.bonus);
  if (item.in_hands) parts.push(item.in_hands);
  // Вещь на исходе — в подсказке клетки, а не только в рюкзаке: на куклу
  // смотрят чаще, и рассыпается вещь именно надетой
  if (wearState(item) === "dying" || wearState(item) === "aging") {
    parts.push("🔧 Износ: " + item.wear_text + wearNote(item));
  }
  return parts.join("\n");
}

function slotHint(slot) {
  // Подсказка при наведении: что надето и что это даёт. В клетке тела вещей
  // может быть две — верхняя одежда и футболка под ней, — и рассказываем про
  // обе: картинкой видно только верхнюю.
  const lines = [];
  if (slot.item) lines.push(wornLine(slot.item, slot.title));
  if (slot.under) lines.push(wornLine(slot.under, slot.under_title));
  if (!lines.length) return "Пусто: " + slot.cell_title;
  return lines.join("\n\n");
}

// Кукла бывает двух родов. В инвентаре она про сборы: нажатие снимает
// вещь. В персонаже — про самого бойца: нажатие рассказывает, что вещь
// даёт, и ничего с ней не делает. Снять надетое случайным нажатием на
// экране, куда заходят посмотреть характеристики, — из тех потерь, за
// которые игра и получает своё «опять слетело».
//
// `own` — своя ли это карточка, `info` — кукла только для показа.
// Клетки колонки, разложенные по рядам. Обычная клетка — ряд из себя
// одной; три колечка идут одним рядом, и ряд этот ровно той же ширины,
// что и квадратная клетка над ним. Группирует страница, а не сервер:
// серверу довольно сказать, какой формы клетка, — где её рисовать,
// видно уже по соседям.
function slotRows(slots) {
  const rows = [];
  slots.forEach((slot) => {
    const last = rows[rows.length - 1];
    if (slot.shape === "ring" && last && last.shape === "ring") {
      last.cells.push(slot);
      return;
    }
    rows.push({ shape: slot.shape || "square", cells: [slot] });
  });
  return rows;
}

function renderSlots(container, slots, own, info) {
  container.textContent = "";
  slotRows(slots).forEach((row) => {
    let box = container;
    if (row.shape === "ring") {
      box = document.createElement("div");
      box.className = "slot-row rings";
      container.appendChild(box);
    }
    row.cells.forEach((slot) => renderSlot(box, slot, own, info));
  });
}

function renderSlot(container, slot, own, info) {
  // Картинкой показываем верхнюю вещь; если её нет, а нижняя есть — нижнюю.
  // Пустой клетка считается, только когда в ней нет ни одной.
  const shown = slot.item || slot.under;
  const box = document.createElement("div");
  box.className =
    "slot " + (slot.shape || "square") + (shown ? "" : " empty");
  box.title = slotHint(slot);
  box.appendChild(
    shown ? slotPicture(shown, slot.placeholder) : emptySlotPicture(slot, box)
  );
  // Обводка ступени на надетой вещи. Кукла открыта всем, кто смотрит
  // карточку, — по цвету рамки соперник и понимает, что вещь не простая
  if (shown && shown.mod && shown.mod.level) {
    box.classList.add("tier", "lvl" + shown.mod.level);
  }
  // Вещь на исходе видно прямо в клетке: рюкзак открывают не каждый
  // день, а рассыпается вещь надетой и посреди боя
  const dying = worstWear(slot);
  if (dying) {
    box.classList.add(dying);
    box.appendChild(wearBadge(dying, worstLeft(slot)));
  }
  box.addEventListener("click", () => {
    haptic((feedback) => feedback.selectionChanged());
    // В клетке тела вещей две: разбираем ту, что видно
    const item = slot.item || slot.under;
    const title = slot.item ? slot.title : slot.under_title;
    if (!item) {
      popup("Слот пуст", "Сюда надевается: " + slot.cell_title + ".");
      return;
    }
    if (info) {
      openWorn(item, title, slot);
      return;
    }
    if (!own) {
      // Чужая кукла внутри всплывающей карточки: открывать над ней
      // вторую створку некуда, и вещь рассказывает о себе запиской
      popup(item.title, slotHint(slot));
      return;
    }
    // Клик по надетой вещи возвращает её в инвентарь, но не молча:
    // промахнуться по слоту легко, а вещь при этом слетает. Спрашиваем
    // не голым «вы уверены?», а той же створкой со свойствами: перед
    // тем как снять, полезно увидеть, что именно теряешь
    openWorn(item, title, slot, () =>
      act("api/unequip", { slot: item.slot || slot.slot })
    );
  });
  container.appendChild(box);
}

function worstWear(slot) {
  // Самая изношенная вещь клетки: под курткой может доживать футболка
  const states = [slot.item, slot.under].filter(Boolean).map(wearState);
  if (states.includes("dying")) return "dying";
  if (states.includes("aging")) return "aging";
  return "";
}

function worstLeft(slot) {
  // Сколько боёв осталось у самой изношенной вещи клетки. По этому числу
  // и красится ключ: три — жёлтый, два — оранжевый, один — красный
  const lives = [slot.item, slot.under]
    .filter((one) => one && wearState(one))
    .map(wearLeft);
  return lives.length ? Math.min(...lives) : 0;
}

// Квадрат в углу клетки: сколько боёв вещи осталось. Три — жёлтый, два —
// оранжевый, один — красный. Сам квадрат и есть предупреждение: ключ
// внутри цветного кружка читался хуже, чем чистый цвет, и требовал
// подложки, которая на пёстрой картинке выглядела случайным овалом
const WEAR_LIGHTS = ["🟥", "🟥", "🟧", "🟨"];

/** Метка износа на клетке. Цвет говорит, сколько боёв вещи осталось. */
function wearBadge(state, left) {
  const mark = document.createElement("span");
  mark.className = "slot-wear " + state;
  mark.textContent = WEAR_LIGHTS[left] || WEAR_LIGHTS[3];
  mark.title = left
    ? "Осталось " + left + " " + fightWord(left)
    : "Вещь на исходе";
  return mark;
}

// Что надето: картинка, свойства и износ. Открывается с куклы персонажа
// и с чужой карточки — там, где вещь показывают, а не снимают
// `takeOff` — что сделать по кнопке «Снять». Не задан, значит вещь
// только показывают: так открывается створка с куклы персонажа.
function openWorn(item, slotTitle, slot, takeOff) {
  openSheet(item.title, slotTitle, true);
  el("sheet-list").appendChild(wornCard(item));
  // Под курткой бывает футболка, и её свойства тоже чьи-то: показываем
  // обе, иначе половина брони так и останется незамеченной
  const other = item === slot.item ? slot.under : null;
  if (other) {
    const head = document.createElement("p");
    head.className = "sheet-note";
    head.textContent = "Под ней: " + slot.under_title;
    el("sheet-list").append(head, wornCard(other));
  }
  if (takeOff) {
    el("sheet-list").appendChild(undressButtons(takeOff));
    return;
  }
  // Снять вещь можно в инвентаре, и сказать об этом стоит здесь: иначе
  // игрок ищет кнопку на экране, где её нарочно нет. Одной строкой на
  // всё окно, а не на каждой карточке: вещей в клетке бывает две, и
  // дважды повторённая подсказка читается как две разные
  const where = document.createElement("p");
  where.className = "sheet-note";
  where.textContent = "Снять — в инвентаре, нажатием на эту же клетку.";
  el("sheet-list").appendChild(where);
}

// Две кнопки под свойствами вещи. «Оставить» стоит первой и просто
// закрывает створку: промахнуться по слоту легко, и уход отсюда без
// последствий должен быть ближе, чем снятие
function undressButtons(takeOff) {
  const row = document.createElement("div");
  row.className = "thing-buttons";
  row.appendChild(
    button("Оставить", { secondary: true, onClick: closeSheet })
  );
  row.appendChild(
    button("Снять", {
      onClick: () => {
        // Створку закрываем до запроса: карточка после снятия
        // перерисовывается целиком, и оставленная поверх неё створка
        // показывала бы вещь, которой на бойце уже нет
        closeSheet();
        takeOff();
      },
    })
  );
  return row;
}

// Клетка картинки у строки с вещью. Форму задаёт слот, а не страница:
// ожерелье рисуется полосой 3:1 — такой же, как в кукле, — иначе квадрат
// срезает цепь с боков, и на прилавке не разглядеть, что покупаешь.
// Кольцо остаётся квадратным: в кукле оно у́же, но в списке товара
// колечко размером с ноготь не разглядел бы никто
// Клетка под картинку товара. Форму называет сервер: квадрат, полоса
// ожерелья или билет пропуска — там же, где лежит и сама картинка
const THING_SHAPES = { wide: " wide", ticket: " ticket" };

function thingPic(item) {
  const pic = document.createElement("div");
  pic.className = "thing-pic" + (THING_SHAPES[item.shape] || "");
  return pic;
}

function wornCard(item) {
  const box = document.createElement("div");
  box.className = "thing";

  const pic = thingPic(item);
  if (item.mod && item.mod.level) pic.classList.add("tier", "lvl" + item.mod.level);
  pic.appendChild(slotPicture(item, item.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "thing-body";

  const title = document.createElement("div");
  title.className = "thing-title";
  title.textContent = item.title;
  if (item.mod && item.mod.star) {
    const star = document.createElement("span");
    star.className = "thing-star lvl" + item.mod.level;
    star.textContent = item.mod.star;
    star.title = item.mod.title + ": " + item.mod.gain;
    title.appendChild(star);
  }
  body.appendChild(title);

  if (item.max_wear) body.appendChild(wearRow(item));

  if (item.bonuses && item.bonuses.length) {
    const label = document.createElement("div");
    label.className = "thing-label";
    label.textContent = "Даёт надетой";
    body.append(label, bonusList(item));
  }
  const worn_arming = armingNote(item);
  if (worn_arming) body.appendChild(worn_arming);
  if (item.in_hands) {
    const hands = document.createElement("div");
    hands.className = "thing-note";
    hands.textContent = item.in_hands;
    body.appendChild(hands);
  }
  const worn_kit = kitNote(item);
  if (worn_kit) body.appendChild(worn_kit);

  box.appendChild(body);
  return box;
}

// ---------- инвентарь ----------

function requirementList(item) {
  const list = document.createElement("ul");
  list.className = "thing-req";
  item.requirements.forEach((need) => {
    const li = document.createElement("li");
    if (!need.ok) li.className = "bad";
    const label = need.emoji ? need.emoji + " " + need.title : need.title;
    // Закрытому классу хвату числа не пишем вовсе: «4 (есть 0)»
    // обещало бы четыре очка, которых у этого класса не будет никогда
    if (need.closed) {
      li.className = "bad closed";
      li.textContent = label + ": классу закрыто";
    } else {
      li.textContent = label + ": " + need.need + " (есть " + need.have + ")";
    }
    list.appendChild(li);
  });
  return list;
}

// Чем берут вещь: вид оружия, хват и требуемое владение — одной строкой.
// Это свойство самой вещи, и говорит оно о вещи, а не о бойце: сколько у
// него вложено, стоит рядом, в требованиях. Строки нет вовсе у того, кому
// владения не нужно, — у одежды и огнестрела
function armingNote(item) {
  if (!item.arming || !item.arming.mastery) return null;
  const note = document.createElement("div");
  note.className = "thing-arming";
  const parts = [];
  if (item.arming.family_title) {
    // Вид и тип урона — одно и то же, и читают их вместе: «Мечи,
    // режущий урон». Вид отвечает на «во что вкладывать очки», тип
    // урона — на «чем это бьёт»
    parts.push(
      item.arming.damage_kind
        ? item.arming.family_title + ", " + item.arming.damage_kind + " урон"
        : item.arming.family_title
    );
  } else if (item.arming.hold_title) {
    parts.push(item.arming.hold_title);
  }
  // Вес словом: «тяжёлое» объясняет, почему рядом ничего не встанет,
  // а «обе руки» одно этого не говорит
  if (item.arming.heavy) parts.push("тяжёлое, обе руки");
  else if (item.arming.hand_title) parts.push(item.arming.hand_title);
  parts.push("владение " + item.arming.mastery);
  note.textContent = item.arming.emoji + " " + parts.join(" · ");
  return note;
}

// Строка комплекта: сколько вещей набора надето и во что это превращает
// его оружие. Текст приходит с сервера целиком — лестницу считает он, а
// не страница: иначе два места считали бы одно и то же по-разному
function kitNote(item) {
  if (!item.kit || !item.kit.code) return null;
  const note = document.createElement("div");
  note.className = "thing-kit" + (item.kit.power > 100 ? " strong" : "");
  note.textContent = item.kit.text;
  return note;
}

function bonusList(item) {
  const list = document.createElement("ul");
  list.className = "thing-gain";
  item.bonuses.forEach((gain) => {
    const li = document.createElement("li");
    // диапазоны и проценты пишем через двоеточие, прибавки — со знаком плюс
    li.textContent =
      gain.text === undefined
        ? gain.emoji + " " + gain.title + " +" + gain.value
        : gain.emoji + " " + gain.title + ": " + gain.text;
    // Сколько в этом числе от мастера: «урон 12–16 (+5)». Число уже
    // посчитано с модификацией, и без подписи не видно, что она там есть
    if (gain.plus) {
      const plus = document.createElement("span");
      plus.className = "gain-plus";
      plus.textContent = " (" + gain.plus + ")";
      li.appendChild(plus);
    }
    // Класс проворачивает оружие по-своему: рядом с числом вещи говорим,
    // во что оно превратится в этих руках.
    if (gain.hint) {
      const hint = document.createElement("span");
      hint.className = "gain-hint";
      hint.textContent = " (" + gain.hint + ")";
      li.appendChild(hint);
    }
    list.appendChild(li);
  });
  return list;
}

function button(text, options) {
  const btn = document.createElement("button");
  btn.type = "button";
  // `neon` — кнопка в стиле бойцовского клуба: та же кнопка, другой
  // вид. Держим её здесь, а не раздаём класс по месту: вид кнопки в
  // городе один, и собирать его в двадцати местах значило бы двадцать
  // раз разойтись
  btn.className =
    "btn"
    + (options && options.secondary ? " secondary" : "")
    + (options && options.neon ? " neon" : "");
  btn.textContent = text;
  if (options && options.disabled) {
    btn.disabled = true;
    if (options.hint) {
      // Заголовок общий: погасшая кнопка бывает не только у вещи —
      // у точки, у работы, у перевода, — и «нельзя надеть» на экране
      // территорий говорило бы про чужое
      btn.addEventListener("click", () => popup("Нельзя", options.hint));
    }
  } else if (options && options.onClick) {
    btn.addEventListener("click", options.onClick);
  }
  return btn;
}

// `bare` — карточка без своих кнопок: вещь показывают, но ничего с ней
// отсюда не делают. Так она выглядит у мастера, где с вещью делают ровно
// одно, и это одно приписывает сама вкладка
function thingCard(item, credits, shop, bare) {
  const box = document.createElement("div");
  // Билет не влезает в клетку товара: он вдвое шире своей высоты, а
  // колонка под картинку узкая и жёсткая. Поэтому у билета своя
  // раскладка — картинка сверху во всю ширину, текст под ней
  box.className = "thing"
    + (item.shape === "ticket" ? " ticket" : "")
    + (shop && !item.unlocked ? " locked" : "");

  const pic = thingPic(item);
  // Модифицированную вещь обводим цветом ступени — так же, как в кукле
  if (item.mod && item.mod.level) pic.classList.add("tier", "lvl" + item.mod.level);
  pic.appendChild(slotPicture(item, item.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "thing-body";

  const title = document.createElement("div");
  title.className = "thing-title";
  title.textContent = item.title;
  // Звёздочка модификации: цвет говорит о ступени, подсказка — что дала
  if (item.mod && item.mod.star) {
    const star = document.createElement("span");
    star.className = "thing-star lvl" + item.mod.level;
    star.textContent = item.mod.star;
    star.title = item.mod.title + ": " + item.mod.gain;
    title.appendChild(star);
  }
  body.appendChild(title);

  const kind = document.createElement("div");
  kind.className = "thing-kind";
  kind.textContent = item.slot_title;
  body.appendChild(kind);

  // Пропуск копится стопкой, как склянка, хоть его и не пьют: без счёта
  // полоса износа «0/1» говорила бы, что талон один, а их может быть пять
  if (!shop && (item.consumable || item.kind === "pass")) {
    const have = document.createElement("div");
    have.className = "thing-have";
    have.textContent = "В рюкзаке: " + item.owned + " шт.";
    body.appendChild(have);

    const running = item.boost ? runningBoost() : null;
    if (running && running.code !== item.code) {
      const warn = document.createElement("div");
      warn.className = "thing-warn";
      warn.textContent = "⚠️ Вытеснит «" + running.title + "»";
      body.appendChild(warn);
    }
  }

  // Полосу износа рисуем только тому, у кого есть шкала: у склянки её нет,
  // и без этой проверки пропуск получал «Износ: undefined»
  if (!shop && !item.consumable && item.max_wear) {
    body.appendChild(wearRow(item));
  }

  if (shop) {
    const price = document.createElement("div");
    price.className = "thing-price" + (item.magic ? " stars" : "");
    price.textContent = item.magic ? item.stars + " ⭐" : item.price + " 💰";
    body.appendChild(price);

    if (item.suits.length) {
      const suits = document.createElement("div");
      suits.className = "thing-suits";
      suits.textContent =
        "Кому: " + item.suits.map((c) => c.emoji + " " + c.title).join(", ");
      body.appendChild(suits);
    }
    if (item.owned) {
      const owned = document.createElement("div");
      owned.className = "thing-owned";
      // Склянки копят стопкой, вещи — штуками: и говорим о них по-разному
      owned.textContent = item.consumable
        ? "🎒 В рюкзаке: " + item.owned + " шт."
        : item.owned > 1
          ? "✔ уже есть, штук: " + item.owned
          : "✔ уже есть";
      body.appendChild(owned);
    }
  }

  const arming = armingNote(item);
  if (arming) body.appendChild(arming);

  const reqLabel = document.createElement("div");
  reqLabel.className = "thing-label";
  reqLabel.textContent = "Требования";
  body.append(reqLabel, requirementList(item));

  if (item.note) {
    const note = document.createElement("div");
    note.className = "thing-note";
    note.textContent = item.note;
    body.appendChild(note);
  }

  if (item.bonuses.length) {
    const gainLabel = document.createElement("div");
    gainLabel.className = "thing-label";
    gainLabel.textContent = item.gain_title || "Даёт надетой";
    body.append(gainLabel, bonusList(item));
  }
  const kit = kitNote(item);
  if (kit) body.appendChild(kit);

  if (shop) {
    const buy = document.createElement("div");
    buy.className = "thing-buttons";
    if (!item.unlocked) {
      const locked = document.createElement("div");
      locked.className = "thing-locked";
      locked.textContent = "🔒 Откроется на " + item.level_required + " уровне";
      body.appendChild(locked);
    } else {
      buy.appendChild(
        item.magic
          ? button("Купить · " + item.stars + " ⭐", {
              onClick: () => buyRelic(item),
            })
          // Цена стоит на кнопке всегда, даже когда её нечем заплатить:
          // «не хватает кредитов» вместо числа не говорит, сколько
          // копить, — а счёт лежит тут же, сверху экрана
          : button("Купить · " + item.price + " 💰", {
              disabled: !item.affordable,
              onClick: () => purchase(item),
            })
      );
      body.appendChild(buy);
    }
    box.appendChild(body);
    return box;
  }

  if (bare) {
    box.appendChild(body);
    return box;
  }

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";

  if (item.consumable) {
    buttons.appendChild(button("Использовать", { onClick: () => usePotion(item) }));
    body.appendChild(buttons);
    box.appendChild(body);
    return box;
  }

  // Пропуск не надевают и не пьют — он ждёт входа в подвал
  if (item.kind === "pass") {
    box.appendChild(body);
    return box;
  }

  // У кольца клеток три, и они равноправны: кнопка одна, а клетку
  // выбирают в окне — там видно, какая свободна, а какую новое кольцо
  // сменит. Три кнопки «надеть» подряд не сказали бы об этом ничего
  if (item.shape === "ring") {
    buttons.appendChild(
      button("Надеть", {
        disabled: !item.can_equip,
        onClick: () => askRingSlot(item),
      })
    );
  } else {
    item.slots.forEach((slot, index) => {
      const text = index === 0 ? "Надеть" : "Во вторую руку";
      buttons.appendChild(
        button(text, {
          secondary: index > 0,
          disabled: !item.can_equip,
          onClick: () => act("api/equip", { item_id: item.id, slot: slot.slot }),
        })
      );
    });
  }

  // Кнопки починки здесь больше нет: чинят у мастера, а не на ходу
  // Сдать можно любую вещь с прилавка, хоть разбитую: износ на выплату
  // не влияет
  if (item.buyback > 0) {
    buttons.appendChild(
      button("Сдать · " + item.buyback + " 💰", {
        secondary: true,
        onClick: () => handIn(item),
      })
    );
  }
  body.appendChild(buttons);

  // Почему «Надеть» погасла — строкой под кнопкой, а не подсказкой на
  // ней: погасшую кнопку не нажать, и объяснение осталось бы
  // ненайденным. Недостача разобрана на части, и видно, что докупать
  const why = blockedHint(item);
  if (why) {
    const locked = document.createElement("div");
    locked.className = "thing-blocked";
    locked.textContent = why;
    body.appendChild(locked);
  }

  box.appendChild(body);
  return box;
}

// Три клетки колец с карточки — в том порядке, в каком они на бойце.
// Берём их из последней отрисованной карточки: что в какой клетке лежит,
// знает она, а не строка рюкзака
function ringCells() {
  if (!cardData) return [];
  return cardData.slots.left
    .concat(cardData.slots.right)
    .filter((cell) => cell.shape === "ring");
}

/** Окно выбора клетки под кольцо.
 *
 * Клетки равноправны, поэтому решает человек: пустую видно пустой,
 * занятую — с тем кольцом, которое в ней стоит, и нажатие на неё
 * кольцо меняет.
 *
 * Окно одно на себя и на бойца отряда: `cells` — чьи клетки
 * показываем, `wear` — что сделать с выбранной. Второе такое окно
 * разошлось бы с первым, и на бойца кольцо надевалось бы иначе, чем
 * на себя, — ровно этим экран бойца и был сломан: вместо клеток он
 * предлагал руки.
 */
function pickRingCell(cells, item, wear) {
  if (!cells || !cells.length) {
    // Клетки ещё не приехали — надеваем в первую: лучше надеть, чем
    // показать пустое окно
    wear(item.slots[0].slot);
    return;
  }
  openSheet("В какой слот?", "Занятую клетку кольцо сменит: прежнее уйдёт в рюкзак.", true);
  const row = document.createElement("div");
  row.className = "ring-pick";
  cells.forEach((cell) => {
    const box = document.createElement("button");
    box.type = "button";
    box.className = "ring-cell" + (cell.item ? " busy" : "");

    const pic = document.createElement("div");
    pic.className = "slot ring" + (cell.item ? "" : " empty");
    pic.appendChild(
      cell.item ? slotPicture(cell.item, cell.placeholder) : emptySlotPicture(cell, pic)
    );

    const name = document.createElement("span");
    name.className = "ring-cell-name";
    name.textContent = cell.item ? cell.item.title : "Пусто";

    box.append(pic, name);
    box.addEventListener("click", () => {
      haptic((feedback) => feedback.selectionChanged());
      wear(cell.slot);
    });
    row.appendChild(box);
  });
  el("sheet-list").appendChild(row);
}

// Кольцо на себя: клетки берём со своей карточки и надеваем обычным
// действием, закрыв окно
function askRingSlot(item) {
  pickRingCell(ringCells(), item, (slot) => {
    closeSheet();
    act("api/equip", { item_id: item.id, slot: slot });
  });
}

// Почему вещь не надеть — порознь, по происхождению недостачи. Уровень и
// характеристики добирают ростом, вид оружия и навык боя — очками, и это
// разные действия: «нужно подрасти: мечи 7» не сказало бы, что делать, а
// одно общее «нельзя» не сказало бы и этого.
//
// Вид и навык названы теми же словами, что столбцы раздачи, и порознь:
// пулы считаются отдельно, раздают их под разными кнопками, и игрок
// должен увидеть в отказе ту кнопку, которую ему открывать
function blockedHint(item) {
  const found = { level: [], family: [], hold: [] };
  const shut = [];
  item.requirements.forEach((need) => {
    if (need.ok) return;
    if (need.closed) {
      shut.push(need.note);
      return;
    }
    const where = need.code === "family" || need.code === "hold" ? need.code : "level";
    found[where].push(need.title.toLowerCase() + " " + need.need);
  });
  // Закрытое классу говорит само за себя и отменяет остальное: советовать
  // подрасти под вещь, которую этот класс не наденет никогда, — издёвка
  if (shut.length) return shut.join(" ");
  const parts = [];
  if (found.level.length) parts.push("Нужно подрасти: " + found.level.join(", "));
  if (found.family.length) {
    parts.push("Нужно владение оружием: " + found.family.join(", "));
  }
  if (found.hold.length) parts.push("Нужны навыки боя: " + found.hold.join(", "));
  return parts.join(". ");
}

// ---------- награда за вход ----------
//
// Окно всплывает при первом за сутки открытии карточки, а если награду не
// забрали — всплывает и дальше, пока не заберут. Невзятое не сгорает, и
// прятать его было бы обманом.

// Окно всплывает один раз за открытие мини-аппа. Карточка перерисовывается
// много раз — после каждого действия, — и решать видимость на каждой
// отрисовке нельзя: окно закрывалось бы само собой под руками.
let dailyShown = false;

// Последняя награда за вход — чтобы окно можно было открыть кнопкой, а не
// только при заходе. Карточка перерисовывается часто, состояние живёт тут
let dailyState = null;

// Окно награды ждёт конца заставки. Очередь на показ встаёт один раз за
// открытие: карточка перерисовывается после каждого действия, и без
// этой памяти в очереди копились бы десятки одинаковых показов
let dailyQueued = false;

function renderDaily(card) {
  const state = card.daily;
  // Значок рядом с рейтингом: на чужой карточке его нет вовсе. Чужие
  // входы в клуб — не наше дело, и забрать за соседа всё равно нечего
  dressDaily(card.is_self === false ? null : state);
  if (!state) return;
  dailyState = state;

  const veil = el("daily-veil");
  if (dailyShown) {
    // Уже показывали: содержимое обновим, а прятать или открывать заново
    // не будем — это решает игрок
    if (veil.classList.contains("hidden")) return;
    fillDaily(state);
    return;
  }
  if (!(state.fresh || state.waiting.length)) {
    veil.classList.add("hidden");
    return;
  }
  if (dailyQueued) return;
  dailyQueued = true;
  // Показываем не сейчас, а когда уйдёт заставка. Условия перепроверяем
  // в тот же миг и по свежему состоянию: пока заставка висела, награду
  // могли забрать с другого устройства
  afterLoader(() => {
    if (!dailyState) return;
    if (!(dailyState.fresh || dailyState.waiting.length)) return;
    if (dailyShown) return;
    dailyShown = true;
    fillDaily(dailyState);
    el("daily-veil").classList.remove("hidden");
  });
}

/** Значок наград в ряду с рейтингом: показать, подписать, одеть.
 *
 * Состояний два, и решает их сервер: рука с подарком, пока награда
 * ждёт, и забранная, когда на сегодня всё. Адрес обеих картинок
 * приходит в `state.icon` — в коде страницы адресов картинок нет.
 *
 * `state` пустой — значка нет совсем: это чужая карточка или сервер,
 * который про календарь ещё не знает.
 */
function dressDaily(state) {
  const gate = el("hero-daily");
  if (!gate) return;
  gate.classList.toggle("hidden", !state);
  if (!state) return;
  gate.classList.toggle("taken", !state.ready);
  gate.setAttribute(
    "aria-label",
    state.ready ? "Забрать награду за вход" : "Награда за вход получена"
  );
  const pic = el("hero-daily-pic");
  if (!state.icon || pic.getAttribute("src") === state.icon) return;
  // Картинка встаёт на место слова только после успешной загрузки, и
  // слово возвращается, если она не доехала
  pic.onload = () => {
    pic.classList.remove("hidden");
    el("hero-daily-word").classList.add("hidden");
  };
  pic.onerror = () => {
    pic.classList.add("hidden");
    el("hero-daily-word").classList.remove("hidden");
  };
  pic.src = state.icon;
}

// Значок открывает то же окно, что открывала кнопка в ряду разделов.
// Слушатель вешается один раз: сам значок из разметки никуда не
// девается, прячется и показывается он классом
el("hero-daily").addEventListener("click", () => {
  haptic((feedback) => feedback.selectionChanged());
  openDaily();
});

// Окно наград за вход: календарь можно открыть в любой момент, а не
// только когда оно всплыло само
function openDaily() {
  if (!dailyState) return;
  dailyShown = true;
  fillDaily(dailyState);
  el("daily-veil").classList.remove("hidden");
}

function fillDaily(state) {
  el("daily-head").textContent = "🎁 Вход в клуб · день " + state.days;
  el("daily-note").textContent = state.waiting.length
    ? "Забирайте — награда ваша."
    : state.next_day
      ? "Сегодня награда получена. Приходите завтра."
      : "Календарь этого месяца пройден. В следующем начнётся заново.";

  // Сетка по семь в ряд. Клетка — это по счёту вход за месяц, а не число
  // месяца: подписывать её днями недели было бы враньём
  const ladder = el("daily-ladder");
  ladder.textContent = "";
  state.ladder.forEach((step) => {
    ladder.appendChild(giftCell(step, state));
  });
  describeGift(state.ladder.find((step) => step.ready) || null, state);

  const buttons = el("daily-buttons");
  buttons.textContent = "";
  if (state.waiting.length) {
    buttons.appendChild(button("Забрать", { onClick: claimDaily }));
  }
  buttons.appendChild(
    button(state.waiting.length ? "Потом" : "Закрыть", {
      secondary: true,
      onClick: () => el("daily-veil").classList.add("hidden"),
    })
  );
}

function giftCell(step, state) {
  const cell = document.createElement("button");
  cell.type = "button";
  cell.className =
    "gift" +
    (step.ready ? " ready" : "") +
    (step.done ? " done" : "") +
    (step.big ? " big" : "");
  cell.title = step.day + "-й день · " + step.title;

  const day = document.createElement("span");
  day.className = "gift-day";
  day.textContent = step.day;
  cell.appendChild(day);

  // Вещь показываем ею самой: 🧪 на все склянки разом ничего не говорит,
  // а картинка — та же, что потом ляжет в рюкзак. За кредиты картинки нет:
  // это не вещь, там и остаётся значок
  const icon = document.createElement("span");
  icon.className = "gift-icon";
  icon.textContent = step.icon;
  cell.appendChild(icon);
  if (step.image) {
    cell.classList.add("has-pic");
    const pic = document.createElement("img");
    // Билет вписываем целиком: он вдвое шире своей высоты, и обрезка
    // по краям съедала у него и название рейда, и отрывную часть
    pic.className = "gift-pic" + (step.wide ? " wide" : "");
    pic.src = step.image;
    pic.alt = step.title;
    // Не доехал файл — убираем картинку, и клетка возвращается к значку:
    // он всё это время лежал под ней, просто был спрятан
    pic.addEventListener("error", () => {
      pic.remove();
      cell.classList.remove("has-pic");
    });
    cell.appendChild(pic);
  }

  // Забранное помечено зелёной галочкой — по ней видно пройденный месяц
  if (step.done) {
    const mark = document.createElement("span");
    mark.className = "gift-mark";
    mark.textContent = "✔";
    cell.appendChild(mark);
  }

  cell.addEventListener("click", () => describeGift(step, state));
  return cell;
}

// Строка под календарём: что лежит в выбранной клетке. Тридцать значков
// сами за себя не скажут, а подписывать каждый негде
function describeGift(step, state) {
  const box = el("daily-pick");
  if (!step) {
    box.textContent = state.next_day
      ? "Нажмите на клетку, чтобы посмотреть, что в ней лежит."
      : "Весь календарь пройден.";
    return;
  }
  const mark = step.done ? " · забрано" : step.ready ? " · ждёт вас" : "";
  box.textContent =
    step.day + "-й день: " + step.icon + " " + step.title + mark +
    (step.note ? " — " + step.note : "");
}

async function claimDaily() {
  if (busy) return;
  busy = true;
  try {
    const data = await post("api/daily", {});
    // Окно закрываем до сообщения, а не после: сообщение блокирует поток
    // до нажатия «ок», и закрытие повисало бы за ним
    el("daily-veil").classList.add("hidden");
    render(data.card, true);
    const done = data.done;
    const parts = done.rewards.map((one) => one.icon + " " + one.title);
    popup("Награда за вход", parts.join("\n"));
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// Приёмы в карточке: что выучено и что предстоит выбрать. Список видят
// все, кто открыл карточку, — соперник должен знать, чего ждать. Развилку
// показываем только хозяину: это про то, чего у бойца ещё нет.
function renderSkills(card) {
  const box = el("skills-box");
  const state = card.abilities;
  if (!state || (!state.known.length && !state.choice)) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  el("skills-count").textContent = "· " + state.known.length + " из " + state.slots;

  // Ряд всегда из четырёх ступеней и с первого уровня: место
  // невзятого приёма занимает заглушка со ступенью, нарисованной
  // прямо на ней. Так видно не только что взято, но и сколько ещё
  // будет, — а это и есть вопрос, с которым в приёмы заходят
  const list = el("skills-list");
  list.textContent = "";
  (state.tiers || []).forEach((step) => {
    list.appendChild(step.known ? skillCard(step.known) : lockedSkill(step));
  });

  // Развилка — отдельной плашкой под списком: её нельзя не заметить
  const old = box.querySelector(".fork");
  if (old) old.remove();
  if (state.choice) box.appendChild(forkCard(state.choice));

  // Про ближайшую ступень словами больше не пишем: её номер нарисован
  // на самой заглушке, и подпись повторяла картинку
  const note = el("skills-note");
  note.textContent = state.choice || state.next_tier
    ? ""
    : // Ступени кончились, а приёмы нет: дальше их берут в школе
      // боевых искусств — за дела в бою и по наименьшей цене
      "Все приёмы своих ступеней взяты. Новый берут в школе боевых " +
      "искусств — за дела в бою.";
}

/** Приём в ряду: картинка и название под ней.

    Прежде строка приёма несла и картинку, и цену, и описание — четыре
    таких подряд читались как список правил, а не как набор приёмов.
    Теперь это плитка: что это за приём, видно по картинке, а всё
    остальное — по нажатию. */
function skillCard(trick) {
  const box = document.createElement("button");
  box.type = "button";
  // Выученный приём горит, как выбранная кнопка раздела: один язык
  // «это у тебя есть» на весь апп
  box.className = "skill on";
  box.addEventListener("click", () => skillSheet(trick));

  const pic = document.createElement("div");
  pic.className = "skill-pic";
  pic.appendChild(slotPicture(trick, trick.icon));
  box.appendChild(pic);

  const title = document.createElement("div");
  title.className = "skill-title";
  title.textContent = trick.title;
  box.appendChild(title);
  return box;
}

/** Пустая ступень: заглушка со ступенью, нарисованной на картинке.
 *
 * Кнопка, а не просто картинка, и кнопка выключенная: это ровно то,
 * чем ступень и является — вариант, который пока не выбрать. Нажимать
 * её незачем, и нажатие ничего бы не открыло: приёма за ней ещё нет,
 * его только предстоит выбрать на развилке.
 *
 * Номер ступени нарисован на самой картинке, поэтому словами он
 * повторяется только для диктора — ему картинка не говорит ничего.
 */
function lockedSkill(step) {
  const box = document.createElement("button");
  box.type = "button";
  box.className = "skill off";
  box.disabled = true;
  box.setAttribute(
    "aria-label", "Приём " + step.tier + " ступени — ещё не выучен"
  );

  const pic = document.createElement("div");
  pic.className = "skill-pic";
  pic.appendChild(slotPicture(step, String(step.tier)));
  box.appendChild(pic);

  const title = document.createElement("div");
  title.className = "skill-title";
  title.textContent = "не выучен";
  box.appendChild(title);
  return box;
}

/** Приём строкой: картинка, цена и описание рядом.

    Своим приёмам в карточке хватает плитки — их боец и так знает. А
    там, где приём выбирают — развилка уровня и прилавок школы, — без
    описания выбора нет: строка и нужна затем, чтобы прочесть, что
    берёшь. */
function skillRow(trick) {
  const box = document.createElement("div");
  box.className = "skill-row";

  const pic = document.createElement("div");
  pic.className = "skill-pic";
  pic.appendChild(slotPicture(trick, trick.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "skill-body";

  const title = document.createElement("div");
  title.className = "skill-title";
  title.textContent = trick.title;
  body.appendChild(title);

  const cost = document.createElement("div");
  cost.className = "skill-cost";
  cost.textContent = trick.cost + " \u26a1 · выучен на " + trick.tier + " уровне";
  body.appendChild(cost);

  const note = document.createElement("div");
  note.className = "skill-note";
  note.textContent = trick.note;
  body.appendChild(note);

  box.appendChild(body);
  return box;
}

/** Приём во всплывашке: крупная картинка, цена и описание. */
function skillSheet(trick) {
  openSheet(trick.title, trick.cost + " \u26a1 · выучен на " + trick.tier
    + " уровне", true);
  const list = el("sheet-list");

  const pic = document.createElement("div");
  pic.className = "skill-wide";
  pic.appendChild(slotPicture(trick, trick.icon));
  list.appendChild(pic);

  const note = document.createElement("p");
  note.className = "skill-note";
  note.textContent = trick.note;
  list.appendChild(note);

  list.appendChild(
    button("Закрыть", { secondary: true, onClick: () => closeSheet() })
  );
}

function forkCard(choice) {
  const box = document.createElement("div");
  box.className = "fork";

  const head = document.createElement("p");
  head.className = "fork-head";
  head.textContent = "🎓 " + choice.tier + " уровень: выберите приём";
  box.appendChild(head);

  const warn = document.createElement("p");
  warn.className = "fork-warn";
  warn.textContent = "Выбор один и навсегда: два других приёма не достанутся.";
  box.appendChild(warn);

  choice.options.forEach((option) => {
    const card = skillRow({ ...option, tier: choice.tier });
    card.classList.add("pickable");
    if (option.own) {
      const mark = document.createElement("span");
      mark.className = "fork-own";
      mark.textContent = "свой";
      card.querySelector(".skill-title").appendChild(mark);
    }
    card.addEventListener("click", () => pickAbility(option, choice.tier));
    box.appendChild(card);
  });
  return box;
}

async function pickAbility(option, tier) {
  if (busy) return;
  const ok = await confirmAction(
    "Выучить «" + option.title + "»?\n\n" +
      "Два других приёма " + tier + " уровня больше не предложат."
  );
  if (!ok) return;
  busy = true;
  try {
    const data = await post("api/ability", { code: option.code });
    render(data.card, true);
    popup(data.done.icon + " " + data.done.title, data.done.note);
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

/** Кошельки над рюкзаком: счёт и наличные в один ряд.

    Деньги стояли строкой среди боевых показателей, где им делать
    нечего, а нужны они ровно здесь — рядом с тем, что покупают. Счёт
    показываем, только когда он открыт: ноль на счету, которого нет,
    обещал бы счёт. */
function renderWallets(card) {
  const box = el("wallets");
  if (!box) return;
  box.textContent = "";
  const money = card.record || {};
  box.classList.toggle("hidden", !card.is_self);
  if (!card.is_self) return;

  const faces = card.wallet || {};
  if (money.has_account && faces.bank) {
    box.appendChild(
      walletTile(faces.bank, num(money.account) + " 💰", "card")
    );
  }
  // Плюс встаёт в ту же строку, что и сумма: своей строкой он
  // растягивал плашку наличных на три ряда, а соседнюю — нет
  const cash = walletTile(
    faces.cash || { emoji: "💰", title: "Наличные" },
    num(money.credits) + " 💰",
    "cash"
  );
  cash.querySelector(".wallet-tile-sum").appendChild(plusButton());
  box.appendChild(cash);
}

/** Плашка кошелька: значок, название и сумма.
 *
 * Значок — нарисованный, и подменяет он смайл только после успешной
 * загрузки: до бакета можно и не достучаться, а плашка с деньгами
 * обязана читаться в любом случае.
 */
function walletTile(face, sum, kind) {
  const box = document.createElement("div");
  box.className = "wallet-tile " + kind;

  // Значок слева во всю высоту плашки, надписи справа столбиком.
  // Карта нарисована горизонтальной, и рядом с текстом она читается
  // карточкой, а над ним — просто картинкой
  const sign = document.createElement("span");
  sign.className = "wallet-sign";
  sign.textContent = face.emoji || "";
  dressWallet(sign, face);

  const said = document.createElement("div");
  said.className = "wallet-tile-side";

  const head = document.createElement("div");
  head.className = "wallet-tile-head";
  const title = document.createElement("span");
  title.className = "wallet-tile-name";
  title.textContent = face.title || "";
  head.appendChild(title);

  const value = document.createElement("div");
  value.className = "wallet-tile-sum";
  const amount = document.createElement("span");
  amount.textContent = sum;
  value.appendChild(amount);

  said.append(head, value);
  box.append(sign, said);
  return box;
}

/** Подменить смайл кошелька нарисованным значком, если он приехал. */
function dressWallet(slot, face) {
  if (!face || !face.image) return;
  const pic = new Image();
  pic.addEventListener("load", () => {
    pic.className = "wallet-pic";
    // Значок — украшение рядом с названием, и своего имени ему не
    // нужно: название стоит тут же
    pic.alt = "";
    slot.textContent = "";
    slot.appendChild(pic);
  });
  pic.src = face.image;
}

function renderBag(card) {
  renderWallets(card);
  const bag = el("bag-box");
  if (!card.is_self) {
    bag.classList.add("hidden");
    return;
  }
  bag.classList.remove("hidden");
  const potions = card.potions || [];
  el("bag-count").textContent = card.inventory.length
    ? "· " + card.inventory.length
    : "";
  // «Рюкзак пуст» — только когда пуст совсем: склянки тоже вещи
  el("bag-empty").classList.toggle(
    "hidden",
    card.inventory.length > 0 || potions.length > 0
  );

  const list = el("bag-list");
  list.textContent = "";
  card.inventory.forEach((item) => {
    list.appendChild(thingCard(item, card.record.credits));
  });

  // Склянки стоят своей полкой: их пьют, а не надевают. Билеты —
  // своей: их не пьют, а предъявляют на входе в рейд, и среди склянок
  // билет читался как склянка, которую забыли выпить
  const drinks = potions.filter((one) => !one.is_pass);
  const passes = potions.filter((one) => one.is_pass);

  const box = el("potion-box");
  box.classList.toggle("hidden", drinks.length === 0);
  el("potion-count").textContent = drinks.length ? "· " + drinks.length : "";
  const shelf = el("potion-list");
  shelf.textContent = "";
  drinks.forEach((potion) => {
    shelf.appendChild(thingCard(potion, card.record.credits));
  });

  const tickets = el("pass-box");
  tickets.classList.toggle("hidden", passes.length === 0);
  el("pass-count").textContent = passes.length ? "· " + passes.length : "";
  const rack = el("pass-list");
  rack.textContent = "";
  passes.forEach((pass) => {
    rack.appendChild(thingCard(pass, card.record.credits));
  });
}

// ---------- раздача свободных очков ----------

// Черновик живёт на странице, пока его не применили: пока боец щёлкает
// плюсами, сервер об этом ничего не знает и знать не должен.
let draft = {};
let cardStats = [];
let freePoints = 0;

function draftTotal() {
  return Object.values(draft).reduce((sum, value) => sum + value, 0);
}

function draftLeft() {
  return freePoints - draftTotal();
}

function statStep(stat) {
  const row = document.createElement("li");
  row.className = "up-row";

  const label = document.createElement("span");
  label.className = "up-name";
  label.textContent = stat.emoji + " " + stat.title;

  const value = document.createElement("span");
  value.className = "up-value";
  const added = draft[stat.code] || 0;
  value.textContent = stat.base + (added ? " + " + added : "");
  if (added) value.classList.add("added");

  const minus = document.createElement("button");
  minus.type = "button";
  minus.className = "step";
  minus.textContent = "−";
  minus.disabled = !added;
  minus.addEventListener("click", () => {
    draft[stat.code] = Math.max(0, (draft[stat.code] || 0) - 1);
    if (!draft[stat.code]) delete draft[stat.code];
    paintUpgradeSheet();
  });

  const plus = document.createElement("button");
  plus.type = "button";
  plus.className = "step";
  plus.textContent = "+";
  plus.disabled = draftLeft() <= 0;
  plus.addEventListener("click", () => {
    if (draftLeft() <= 0) return;
    draft[stat.code] = (draft[stat.code] || 0) + 1;
    haptic((feedback) => feedback.selectionChanged());
    paintUpgradeSheet();
  });

  row.append(label, minus, value, plus);
  return row;
}

// ---------- владение оружием ----------
//
// Два пула: вид оружия и хват. Очки приходят по одному за уровень в
// каждый, и переносить между пулами нельзя. Раскладывают их во
// всплывашке — как и очки характеристик, — а на экране остаётся то,
// что уже вложено, и кнопка, когда есть чем распорядиться.
//
// Рекомендации класса подсвечены, но ничего не запрещают: вкладывать
// можно куда угодно, и у танка с мечами свои резоны.

let masteryDraft = {};

function masteryRows(card) {
  const held = card.mastery;
  return held ? held.families.concat(held.holds) : [];
}

function masteryDraftIn(pool, card) {
  // Сколько из заявки уходит в этот пул: пулы считаются порознь, и
  // «+» в видах не должен гаснуть из-за разложенных хватов
  const codes = ((card.mastery || {})[pool === "family" ? "families" : "holds"]
    || []).map((one) => one.code);
  return codes.reduce((sum, code) => sum + (masteryDraft[code] || 0), 0);
}

function masteryLeft(pool, card) {
  const free = ((card.mastery || {}).free || {})[pool] || 0;
  return free - masteryDraftIn(pool, card);
}

// Столбец на пул: что в нём раздают, куда это пишется на экране, какой
// кнопкой открывается и как подписана всплывашка. Пулы и прежде
// считались порознь, но на экране стояли одним списком под одной
// кнопкой: два счёта складывались в одно число, и по нему нельзя было
// понять, чего именно свободно
const MASTERY_POOLS = {
  family: {
    key: "families",
    list: "mastery-families",
    button: "mastery-up-family",
    label: "Владение",
    title: "Владение оружием",
    note: "Очки вида оружия. Навыки боя считаются отдельно",
  },
  hold: {
    key: "holds",
    list: "mastery-holds",
    button: "mastery-up-hold",
    label: "Навыки",
    title: "Навыки боя",
    note: "Очки навыков боя. Владение оружием считается отдельно",
  },
};

/** Какой пул сейчас раздают. Всплывашка на экране одна, и столбец, из
 *  которого в неё вошли, должен пережить перерисовку её строк */
let masteryPool = "family";

/** Что вложено, строками: направление, значение и знак рекомендации.
 *
 * Строки те же, что в атаке с защитой: подпись слева, число справа и
 * моноширинные цифры. Прежде это был общий `row` на весь апп — в узком
 * столбце он подпись с числом не разводил вовсе. Значка направления в
 * строке нет: семь картинок в двух столбцах читались раньше слов, а
 * выбирают тут по словам.
 */
function paintMastery(card) {
  const panel = el("hero-mastery");
  if (!panel) return;
  // Городским раздавать нечего: оружие приходит вместе с ними
  panel.classList.toggle("hidden", !card.mastery || !card.is_self);

  Object.entries(MASTERY_POOLS).forEach(([pool, how]) => {
    const box = el(how.list);
    const btn = el(how.button);
    if (box) {
      box.textContent = "";
      ((card.mastery || {})[how.key] || []).forEach((one) => {
        // Закрытому классу навыку показываем прочерк, а не ноль: ноль
        // читается как «пока не вложил», а вкладывать там нечего
        const line = heroLine(one.title, one.closed ? "—" : one.level);
        if (one.advised) line.classList.add("advised");
        if (one.closed) {
          line.classList.add("closed");
          if (one.note) line.title = one.note;
        }
        box.appendChild(line);
      });
    }
    if (!btn) return;
    const free = ((card.mastery || {}).free || {})[pool] || 0;
    btn.classList.toggle("hidden", free <= 0 || !card.mastery || !card.is_self);
    btn.textContent = how.label + " (" + free + ")";
  });
}

function openMastery(pool) {
  if (!cardData || !cardData.mastery) return;
  if (masteryLeft(pool, cardData) <= 0) return;
  masteryPool = pool;
  masteryDraft = {};
  const how = MASTERY_POOLS[pool];
  openSheet(how.title, how.note, true);
  paintMasterySheet();
}

function paintMasterySheet() {
  const box = el("sheet-list");
  if (!box || !cardData) return;
  box.textContent = "";

  const pool = masteryPool;
  const how = MASTERY_POOLS[pool];
  const head = document.createElement("p");
  head.className = "up-free";
  head.textContent =
    "Свободных очков: " + masteryLeft(pool, cardData)
    + " из " + ((cardData.mastery.free || {})[pool] || 0);
  box.appendChild(head);
  const rows = document.createElement("ul");
  rows.className = "rows";
  (cardData.mastery[how.key] || []).forEach((one) => {
    rows.appendChild(masteryStep(one, pool));
  });
  box.appendChild(rows);

  const buttons = document.createElement("div");
  buttons.className = "up-buttons";
  const save = document.createElement("button");
  save.type = "button";
  save.className = "save";
  save.textContent = "Сохранить";
  save.disabled = !masteryTotal();
  save.addEventListener("click", applyMastery);
  const reset = document.createElement("button");
  reset.type = "button";
  reset.className = "reset";
  reset.textContent = "Сбросить";
  reset.disabled = !masteryTotal();
  reset.addEventListener("click", () => {
    masteryDraft = {};
    paintMasterySheet();
  });
  buttons.append(save, reset);
  box.appendChild(buttons);
}

function masteryStep(one, pool) {
  const row = document.createElement("li");
  row.className = "up-row mastery-row" + (one.advised ? " advised" : "");

  const label = document.createElement("span");
  label.className = "up-name";
  label.textContent = one.title;

  // Закрытый классу навык стоит в списке, но без кнопок и без числа:
  // убрать строку значило бы спрятать правило класса, и игрок гадал
  // бы, почему навыков два вместо трёх. Причина — той же фразой, что
  // скажет отказ сервера, если нажатие всё-таки до него доедет
  if (one.closed) {
    row.className = "up-row mastery-row closed";
    const said = document.createElement("span");
    said.className = "up-value";
    said.textContent = "закрыто";
    if (one.note) row.title = one.note;
    row.append(label, said);
    return row;
  }

  const value = document.createElement("span");
  value.className = "up-value";
  const added = masteryDraft[one.code] || 0;
  value.textContent = one.level + (added ? " + " + added : "");
  if (added) value.classList.add("added");

  const minus = document.createElement("button");
  minus.type = "button";
  minus.className = "step";
  minus.textContent = "−";
  minus.disabled = !added;
  minus.addEventListener("click", () => {
    masteryDraft[one.code] = Math.max(0, (masteryDraft[one.code] || 0) - 1);
    if (!masteryDraft[one.code]) delete masteryDraft[one.code];
    paintMasterySheet();
  });

  const plus = document.createElement("button");
  plus.type = "button";
  plus.className = "step";
  plus.textContent = "+";
  plus.disabled = masteryLeft(pool, cardData) <= 0;
  plus.addEventListener("click", () => {
    if (masteryLeft(pool, cardData) <= 0) return;
    masteryDraft[one.code] = (masteryDraft[one.code] || 0) + 1;
    haptic((feedback) => feedback.selectionChanged());
    paintMasterySheet();
  });

  row.append(label, minus, value, plus);
  return row;
}

function masteryTotal() {
  return Object.values(masteryDraft).reduce((sum, one) => sum + one, 0);
}

async function applyMastery() {
  if (busy || !masteryTotal()) return;
  // Называем выбор словами: человек соглашается с тем, что увидит в
  // карточке, — «+2 к мечам», а не «2 очка»
  const named = masteryRows(cardData)
    .filter((one) => masteryDraft[one.code])
    .map((one) => "+" + masteryDraft[one.code] + " · " + one.title)
    .join("\n");
  const ok = await confirmAction(
    "Сохранить выбор:\n" + named + "\n\nПоменять его будет уже нельзя."
  );
  if (!ok) return;

  busy = true;
  const spent = masteryTotal();
  try {
    const data = await post("api/mastery", masteryDraft);
    masteryDraft = {};
    closeSheet();
    render(data.card, true);
    haptic((feedback) => feedback.notificationOccurred("success"));
    popup(
      "🎯 " + MASTERY_POOLS[masteryPool].title + ": рост",
      "Вложено очков: " + spent + "."
    );
  } catch (error) {
    popup(MASTERY_POOLS[masteryPool].title, error.message);
  } finally {
    busy = false;
  }
}

/** Зелёная кнопка под характеристиками — всё, что от раздачи очков
 * остаётся на экране.
 *
 * Прежде список с «−» и «+» стоял прямо в карточке и занимал её
 * ровно в те дни, когда очки есть, то есть в самые частые. Теперь он
 * во всплывашке, а на экране — кнопка, и только когда раздавать
 * действительно есть что.
 */
function paintUpgrade() {
  const btn = el("hero-up");
  if (!btn) return;
  btn.classList.toggle("hidden", freePoints <= 0);
  if (freePoints <= 0) {
    draft = {};
    return;
  }
  btn.textContent = "Улучшения (" + freePoints + ")";
}

/** Всплывашка раздачи: строка на характеристику, «−», «+» и итог.
 *
 * Окно посередине экрана, как у вещи: раздача короткая, и поднимать
 * ради неё лист снизу незачем.
 */
function openUpgrade() {
  if (freePoints <= 0) return;
  openSheet("Распределить очки", "", true);
  paintUpgradeSheet();
}

function paintUpgradeSheet() {
  const box = el("sheet-list");
  if (!box) return;
  box.textContent = "";

  const free = document.createElement("p");
  free.className = "up-free";
  free.textContent =
    "✨ Свободных очков: " + draftLeft() + " из " + freePoints;
  box.appendChild(free);

  const rows = document.createElement("div");
  cardStats.forEach((stat) => rows.appendChild(statStep(stat)));
  box.appendChild(rows);

  const buttons = document.createElement("div");
  buttons.className = "up-buttons";

  const save = document.createElement("button");
  save.type = "button";
  save.className = "save";
  save.textContent = "Сохранить";
  save.disabled = draftTotal() <= 0;
  save.addEventListener("click", applyUpgrade);
  buttons.appendChild(save);

  // «Сбросить» стоит всегда, а не появляется с первым выбором: кнопка,
  // выскакивающая под пальцем, уводит нажатие на соседнюю
  const reset = document.createElement("button");
  reset.type = "button";
  reset.className = "reset";
  reset.textContent = "Сбросить";
  reset.disabled = draftTotal() <= 0;
  reset.addEventListener("click", () => {
    draft = {};
    paintUpgradeSheet();
  });
  buttons.appendChild(reset);
  box.appendChild(buttons);

  const note = document.createElement("p");
  note.className = "up-note";
  note.textContent = "После сохранения поменять выбор будет уже нельзя.";
  box.appendChild(note);
}

async function applyUpgrade() {
  if (busy || draftTotal() <= 0) return;
  // Называем выбор словами, а не числом очков: человек соглашается с тем,
  // что увидит на карточке, — «+2 к силе», а не «2 очка».
  const chosen = cardStats
    .filter((stat) => draft[stat.code])
    .map((stat) => "+" + draft[stat.code] + " к " + stat.dative)
    .join("\n");
  const ok = await confirmAction(
    "Сохранить выбор:\n" + chosen + "\n\nПоменять его будет уже нельзя."
  );
  if (!ok) return;

  busy = true;
  const spent = draftTotal();
  try {
    const data = await post("api/upgrade", draft);
    draft = {};
    closeSheet();
    render(data.card, true);
    haptic((feedback) => feedback.notificationOccurred("success"));
    popup(
      "✨ Характеристики выросли",
      "Вложено очков: " + spent + "."
        + (data.left ? "\nОсталось свободных: " + data.left + "." : "")
    );
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// ---------- действующие эффекты ----------

// Сколько эффекту осталось, считаем от отметки, снятой при отрисовке:
// часы на телефоне могут расходиться с серверными.
let effects = [];
let effectsAt = 0;

function spell(seconds) {
  const left = Math.max(0, Math.round(seconds));
  const hours = Math.floor(left / 3600);
  const minutes = Math.floor((left % 3600) / 60);
  if (hours && minutes) return hours + " ч " + minutes + " мин";
  if (hours) return hours + " ч";
  if (minutes) return minutes + " мин";
  return left + " сек";
}

function paintEffects() {
  const passed = (Date.now() - effectsAt) / 1000;
  const live = effects.filter((effect) => effect.seconds_left - passed > 0);
  // Травма живёт в той же строке, что и эликсиры: и то и другое висит на
  // бойце по часам. Только эликсир даёт, а травма отнимает — отсюда и
  // красная плашка, и место в начале строки
  const hurt = injuryChip(passed);
  ["effects", "hero-effects"].forEach((id) => {
    const box = el(id);
    box.textContent = "";
    box.classList.toggle("hidden", live.length === 0 && !hurt);
    if (hurt) box.appendChild(hurt.cloneNode(true));
    live.forEach((effect) => {
      const chip = document.createElement("span");
      chip.className = "effect";
      chip.textContent =
        effect.emoji + " " + effect.title + " · " + spell(effect.seconds_left - passed);
      chip.title = effect.gain;
      box.appendChild(chip);
    });
  });
  // Эффект догорел — в характеристиках он больше не учитывается, значит
  // карточку пора перечитать. Список сужаем сразу, иначе будем звать сервер
  // каждую секунду.
  if (live.length < effects.length) {
    effects = live;
    refresh();
  }
  // То же и с травмой: отлежала своё — характеристика вернулась, и
  // карточку надо перечитать. Забываем её сразу, чтобы не звать сервер
  // на каждой секунде
  if (injury && !hurt) {
    injury = null;
    refresh();
  }
}

// Травма бойца по последней карточке: код, слова и сколько осталось
let injury = null;

function injuryChip(passed) {
  if (!injury || !injury.text) return null;
  const left = Math.max(0, (injury.seconds_left || 0) - passed);
  if (left <= 0) return null;
  const chip = document.createElement("span");
  chip.className = "effect hurt";
  // Слова приходят с сервера целиком, а тикающий остаток дописываем на
  // месте: перечитывать карточку каждую секунду ради минуты незачем
  chip.textContent =
    "🤕 " + injury.hurt_title[0].toUpperCase() + injury.hurt_title.slice(1) +
    ": " + injury.title + ". Ещё " + longSpell(left) + ".";
  if (injury.crippled) chip.textContent += " Драться нельзя.";
  return chip;
}

// «10 часов 15 минут» — словами, как это написано в карточке
function longSpell(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const parts = [];
  if (hours) parts.push(hours + " " + plural(hours, "час", "часа", "часов"));
  if (minutes) {
    parts.push(minutes + " " + plural(minutes, "минута", "минуты", "минут"));
  }
  return parts.length ? parts.join(" ") : "меньше минуты";
}

function plural(count, one, few, many) {
  const last = count % 10;
  const pair = count % 100;
  if (pair >= 11 && pair <= 14) return many;
  if (last === 1) return one;
  if (last >= 2 && last <= 4) return few;
  return many;
}

function startEffects(list, hurt) {
  effects = list || [];
  injury = hurt && hurt.text ? hurt : null;
  effectsAt = Date.now();
  paintEffects();
}

// ---------- магазин ----------

// Что показывать на прилавке. Фильтр один — тип вещи; уровень не фильтруем:
// закрытое и так свёрнуто в конце каждой полки.
const filters = { slot: "all" };

/** Поле с подписью: подпись сверху, само поле под ней.
 *
 * Числовое поле без подписи читается как попало: ноль в нём может
 * означать что угодно, и угадывать это игрок не должен.
 */
function field(title, inner) {
  const box = document.createElement("div");
  box.className = "field";
  const head = document.createElement("div");
  head.className = "field-head";
  head.textContent = title;
  box.append(head, inner);
  return box;
}

function chip(label, active, onClick, extraClass) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "chip" + (active ? " on" : "") + (extraClass ? " " + extraClass : "");
  btn.textContent = label;
  btn.addEventListener("click", () => {
    haptic((feedback) => feedback.selectionChanged());
    onClick();
  });
  return btn;
}

function pickSlot(value) {
  filters.slot = value;
  renderShop(shopData);
}

function shownItems(section) {
  return section.items.filter((item) => item.unlocked);
}

function hiddenItems(section) {
  return section.items.filter((item) => !item.unlocked);
}

function renderFilters(data) {
  const types = el("filter-type");
  types.textContent = "";
  types.appendChild(chip("Все", filters.slot === "all", () => pickSlot("all")));
  data.sections.forEach((section) => {
    types.appendChild(
      chip(section.title, filters.slot === section.slot, () => pickSlot(section.slot))
    );
  });
}

function shelf(section) {
  const shown = shownItems(section);
  const locked = hiddenItems(section);
  // Пустую полку прячем, только когда её отфильтровали. Раздел, в котором
  // товара ещё нет вовсе, показываем: пусть видно, что он готовится.
  if (!shown.length && !locked.length && section.items.length) return null;

  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = section.title;
  const count = document.createElement("span");
  count.className = "shelf-count";
  count.textContent = "открыто " + section.open + " из " + section.items.length;
  head.appendChild(count);
  box.appendChild(head);

  const list = document.createElement("div");
  list.className = "shelf-list";
  if (!section.items.length) {
    const soon = document.createElement("p");
    soon.className = "shelf-empty";
    soon.textContent = "Скоро завезут.";
    list.appendChild(soon);
  }
  shown.forEach((item) => list.appendChild(thingCard(item, 0, true)));
  box.appendChild(list);

  // Закрытое не мозолит глаза, но посмотреть, к чему готовиться, можно
  if (locked.length) {
    const hidden = document.createElement("div");
    hidden.className = "shelf-list hidden";
    locked.forEach((item) => hidden.appendChild(thingCard(item, 0, true)));

    const toggle = button("🔒 Показать закрытые · " + locked.length, {
      secondary: true,
      onClick: () => {
        const stashed = hidden.classList.toggle("hidden");
        toggle.textContent = stashed
          ? "🔒 Показать закрытые · " + locked.length
          : "Свернуть закрытые";
      },
    });
    toggle.classList.add("shelf-toggle");
    box.append(toggle, hidden);
  }
  return box;
}

function shopNote(data) {
  // Фанатский прилавок открывается целиком и сразу: там одна ступень,
  // и «следующая партия» на ней не бывает
  if (data.service === "fan") {
    return "Экипировка своей команды: одна ступень, десятый уровень. "
      + "Копится долго — зато носится до конца.";
  }
  const next = data.sections
    .flatMap((section) => section.items)
    .filter((item) => !item.unlocked)
    .reduce((min, item) => Math.min(min, item.level_required), 99);
  return next < 99
    ? "Товар открывается уровнем. Следующая партия — на " + next + " уровне."
    : "Открыто всё, что есть на прилавке.";
}

// Какая лавка открыта на вкладке магазинов
let shopSection = "club";

// Как называется прилавок, на который смотрят. Раньше лавка была одна и
// звалась «Лавкой клуба»; теперь это дома на карте, и у каждого своё имя
const SHOP_TITLES = {
  weapons: "🗡 Оружейный магазин",
  clothes: "👕 Магазин одежды",
  potions: "💊 Аптека",
  fan: "🧣 Магазин «Северный Вал»",
  jewel: "💍 Ювелирный магазин",
  market: "🤝 Комиссионный магазин",
};

function openShop() {
  pickShopSection("club");
  showTab("shop");
}

function pickShopSection(name) {
  shopSection = name;
  el("shop-club").classList.toggle("hidden", name !== "club");
  el("shop-market").classList.toggle("hidden", name !== "market");
  if (name === "market") {
    el("shop-title").textContent = SHOP_TITLES.market;
    loadMarket();
  }
}

function renderShop(data) {
  shopData = data;
  el("shop-purse").textContent = "";
  el("shop-purse").appendChild(purse(data.credits));
  el("shop-note").textContent = shopNote(data);
  el("shop-title").textContent = SHOP_TITLES[data.service] || "🏪 Лавка";
  renderFilters(data);

  const list = el("shop-list");
  list.textContent = "";
  // Кошелёк — над прилавком: цены на витрине уже посчитаны под него,
  // и переключают его здесь же, а не сходив за этим в банк
  list.appendChild(walletBar(data.purse, loadShop));
  data.sections
    .filter((section) => filters.slot === "all" || section.slot === filters.slot)
    .forEach((section) => {
      const shelved = shelf(section);
      if (shelved) list.appendChild(shelved);
    });
  el("shop-empty").classList.toggle("hidden", list.childElementCount > 0);
}

// ---------- комиссионка ----------
//
// Вещи игроков лежат на тех же полках по типам, что и товар лавки. Всё, что
// тут можно сделать, уходит одной ручкой: выставить своё, снять своё, купить
// чужое — и в ответ приходит вся полка целиком.

let marketData = null;
let marketBusy = false;

async function loadMarket() {
  try {
    const response = await fetch("api/market", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (response.status === 404) {
      el("market-note").textContent = "Сначала заведи бойца в личке бота.";
      return;
    }
    if (!response.ok) throw new Error("Комиссионка не отвечает.");
    renderMarket(await response.json());
  } catch (error) {
    el("market-note").textContent = error.message;
  }
}

async function buyLot(lot) {
  // Чужая вещь стоит столько, сколько попросили, — спрашиваем так же, как
  // и на прилавке клуба
  const ok = await askConfirm(
    "🛍 Покупка",
    "Вы приобретаете предмет " + lot.title + " за " + lot.price + " кредитов"
  );
  if (ok) marketAction({ action: "buy", lot_id: lot.id });
}

async function marketAction(payload) {
  if (marketBusy) return;
  marketBusy = true;
  // Всё, что между поднятым флагом и `finally`, обязано лежать внутри `try`:
  // иначе любой бросок оставляет флаг поднятым, и кнопки замолкают навсегда
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/market", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const body = await response.json();
    if (!response.ok) {
      popup("Комиссионка", body.error || "Не вышло.");
      return;
    }
    renderMarket(body);
    // Кошелёк и рюкзак поменялись — перечитываем карточку и лавку
    shopData = null;
    refresh();
  } catch (error) {
    popup("Комиссионка", error.message);
  } finally {
    marketBusy = false;
  }
}

function marketFollowsBag() {
  // Открыта комиссионка — перечитываем сразу, закрыта — забываем прошлый
  // ответ, чтобы при следующем заходе он не подсунул старый рюкзак
  const open = shopSection === "market" && !el("shop").classList.contains("hidden");
  if (open) loadMarket();
  else marketData = null;
}

// Комиссионка живёт двумя делами, и они не смешиваются: за одним сюда
// приходят купить, за другим — сдать. Раньше они лежали одним свитком,
// и покупателю приходилось пролистывать собственный рюкзак, чтобы
// добраться до чужих лотов.
const MARKET_TABS = [
  ["shelf", "🛒 Прилавок"],
  ["mine", "🤝 Продать своё"],
];
let marketTab = "shelf";

function pickMarketTab(name) {
  marketTab = name;
  if (marketData) renderMarket(marketData);
}

// Прилавок — это чужое. Свои лоты стоят на второй вкладке, рядом с
// рюкзаком: снять с продажи — дело продавца, а не покупателя
function othersShelves(data) {
  return data.sections
    .map((section) => ({
      ...section,
      items: section.items.filter((lot) => !lot.mine),
    }))
    .filter((section) => section.items.length);
}

function renderMarket(data) {
  marketData = data;
  el("shop-purse").textContent = "";
  el("shop-purse").appendChild(purse(data.credits));

  const shelves = othersShelves(data);
  const strangers = shelves.reduce((all, row) => all + row.items.length, 0);
  const mine = data.mine || [];
  el("market-note").textContent = marketTab === "shelf"
    ? strangers
      ? "Вещи игроков клуба. Клуб берёт " + data.fee + "% с каждой продажи."
      : "На прилавке пусто: чужого никто не выставил."
    : "Выставленное ждёт покупателя. Клуб берёт " + data.fee + "% с продажи.";

  const body = el("market-body");
  body.textContent = "";
  body.appendChild(walletBar(data.purse, loadMarket));

  const tabs = document.createElement("div");
  tabs.className = "bubbles";
  tabs.id = "market-tabs";
  MARKET_TABS.forEach(([code, label]) => {
    const count = code === "shelf" ? strangers : mine.length + data.sellable.length;
    tabs.appendChild(
      chip(
        count ? label + " · " + count : label,
        marketTab === code,
        () => pickMarketTab(code)
      )
    );
  });
  body.appendChild(tabs);

  if (marketTab === "shelf") {
    if (!shelves.length) body.appendChild(emptyShelf("Чужих вещей сейчас нет."));
    shelves.forEach((section) => body.appendChild(marketShelf(section)));
    return;
  }
  if (mine.length) body.appendChild(mineBox(mine));
  body.appendChild(sellBox(data));
}

function emptyShelf(said) {
  const box = document.createElement("section");
  box.className = "shelf";
  const empty = document.createElement("p");
  empty.className = "shelf-empty";
  empty.textContent = said;
  box.appendChild(empty);
  return box;
}

function mineBox(mine) {
  // Что уже стоит на прилавке от тебя: отсюда же и снимается
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "📤 На продаже";
  const count = document.createElement("span");
  count.className = "shelf-count";
  count.textContent = "лотов " + mine.length;
  head.appendChild(count);
  box.appendChild(head);

  const list = document.createElement("div");
  list.className = "shelf-list";
  mine.forEach((lot) => list.appendChild(lotCard(lot)));
  box.appendChild(list);
  return box;
}

function sellBox(data) {
  // Что можно выставить: всё, что лежит в рюкзаке и не надето
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🎒 В рюкзаке";
  box.appendChild(head);

  if (!data.sellable.length) {
    const empty = document.createElement("p");
    empty.className = "shelf-empty";
    empty.textContent = "В рюкзаке пусто. Надетое сначала снимают.";
    box.appendChild(empty);
    return box;
  }
  const list = document.createElement("div");
  list.className = "shelf-list";
  data.sellable.forEach((row) => list.appendChild(sellCard(row)));
  box.appendChild(list);
  return box;
}

function sellCard(row) {
  const box = document.createElement("div");
  box.className = "thing";

  const pic = thingPic(row);
  pic.appendChild(slotPicture(row, row.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "thing-body";

  const title = document.createElement("div");
  title.className = "thing-title";
  title.textContent = row.title;
  const kind = document.createElement("div");
  kind.className = "thing-kind";
  kind.textContent = row.slot_title;
  // Износ — той же строкой, что и в рюкзаке: вещь на грани здесь видно
  // особенно кстати, за такую на комиссионке не дадут ничего
  const wear = wearRow(row);
  const hint = document.createElement("div");
  hint.className = "thing-note";
  hint.textContent = row.hint;
  body.append(title, kind, wear, hint);

  const line = document.createElement("div");
  line.className = "sell-line";
  const price = document.createElement("input");
  price.type = "number";
  price.className = "sell-price";
  price.min = String(row.min_price);
  if (row.max_price) price.max = String(row.max_price);
  price.value = String(row.min_price);
  price.setAttribute("aria-label", "Цена");
  line.appendChild(price);
  line.appendChild(
    button("Выставить", {
      onClick: () =>
        marketAction({
          action: "sell",
          item_id: row.id,
          price: Number(price.value) || 0,
        }),
    })
  );
  body.appendChild(line);

  box.appendChild(body);
  return box;
}

function marketShelf(section) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = section.title;
  const count = document.createElement("span");
  count.className = "shelf-count";
  count.textContent = "лотов " + section.items.length;
  head.appendChild(count);
  box.appendChild(head);

  const list = document.createElement("div");
  list.className = "shelf-list";
  section.items.forEach((lot) => list.appendChild(lotCard(lot)));
  box.appendChild(list);
  return box;
}

function lotCard(lot) {
  const box = document.createElement("div");
  box.className = "thing" + (lot.mine ? " mine" : "");

  const pic = thingPic(lot);
  pic.appendChild(slotPicture(lot, lot.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "thing-body";

  const title = document.createElement("div");
  title.className = "thing-title";
  title.textContent = lot.title;
  const kind = document.createElement("div");
  kind.className = "thing-kind";
  kind.textContent = lot.slot_title;
  const seller = document.createElement("div");
  seller.className = "thing-seller";
  seller.textContent = lot.mine ? "Твой лот" : "Продаёт: " + lot.seller;
  // Чужую вещь на грани покупатель обязан видеть до, а не после покупки
  const wear = wearRow(lot);
  const price = document.createElement("div");
  price.className = "thing-price";
  price.textContent = lot.price + " 💰";
  if (lot.shop_price) price.textContent += " · в лавке " + lot.shop_price + " 💰";
  body.append(title, kind, seller, wear, price);

  if (lot.mine) {
    const take = document.createElement("div");
    take.className = "thing-note";
    take.textContent = "Продадут — придёт " + lot.payout + " 💰 (клуб возьмёт " +
      lot.fee + ")";
    body.appendChild(take);
  }

  const lot_arming = armingNote(lot);
  if (lot_arming) body.appendChild(lot_arming);

  const reqLabel = document.createElement("div");
  reqLabel.className = "thing-label";
  reqLabel.textContent = "Требования";
  body.append(reqLabel, requirementList(lot));

  if (lot.bonuses.length) {
    const gainLabel = document.createElement("div");
    gainLabel.className = "thing-label";
    gainLabel.textContent = "Даёт надетой";
    body.append(gainLabel, bonusList(lot));
  }

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    lot.mine
      ? button("Снять с продажи", {
          secondary: true,
          onClick: () => marketAction({ action: "withdraw", lot_id: lot.id }),
        })
      // Цена на кнопке стоит всегда — и когда кредитов не хватает тоже
      : button("Купить · " + lot.price + " 💰", {
          disabled: !lot.affordable,
          onClick: () => buyLot(lot),
        })
  );
  body.appendChild(buttons);

  box.appendChild(body);
  return box;
}

const SCREENS = [
  "club", "map", "shop", "magic", "workshop", "hospital", "insurance", "gym",
  "bank", "hr", "work", "school", "police", "mafia", "flats", "post", "tavern",
  "study", "turf", "crowd", "elections", "trade", "house", "prison", "arena",
  "cars", "dorm", "charge", "dojo", "barber", "wash", "court", "blackout",
  "casino", "bag", "hero",
];
// Вкладок меньше, чем экранов: лавки открываются с карты, а не с панели.
// Пока в них стоишь, горит «Карта» — оттуда в них и пришли.
// Своей вкладки у клана нет: состав и имущество лежат в особняке, а
// быстрая правка состава — в карточке, под местоположением
const TABS = ["club", "map", "bag", "hero"];
const OPENED_FROM = {
  shop: "map", magic: "map", workshop: "map", hospital: "map", trade: "map",
  insurance: "map", gym: "map", bank: "map", hr: "map", work: "map",
  school: "map", police: "map", mafia: "map", flats: "map", post: "map",
  tavern: "map", study: "map", turf: "map", crowd: "map",
  elections: "map", house: "map", prison: "map", arena: "map", cars: "map",
  dorm: "map", charge: "map", dojo: "map", barber: "map", wash: "map",
  court: "map", blackout: "map", casino: "map",
};
let lastTab = "hero";

/** Какая кнопка внизу горит на этом экране.

    Дом на карте подсвечивает «Карту»: боец пришёл туда ногами, и
    вернуться ему на карту. Экран клуба обслуживает и дома (сам клуб,
    казино, стадион, часть), и справочную за нижней кнопкой — поэтому
    горящая кнопка у него зависит не от экрана, а от того, как в него
    вошли. Прежде он всегда зажигал «Клуб», и Бойцовский клуб был
    единственным домом города, выпадавшим из «Карты». */
function litTab(name) {
  if (name === "club") return clubHouse === "info" ? "club" : "map";
  return OPENED_FROM[name] || name;
}

// Нарисованные иконки нижней панели. Лежат в статике приложения: во
// время боя и так качаются атласы, и ещё одна зависимость от бакета
// панели ни к чему.
//
// Эмодзи в ячейке — не заглушка на время, а честный запасной вариант.
// Картинка может не приехать: медленная сеть, пустая папка, опечатка в
// имени, — и панель обязана остаться работоспособной. Поэтому эмодзи
// стоит в вёрстке, а картинка подменяет его ТОЛЬКО после успешной
// загрузки: ошибка не меняет ничего, и человек даже не узнает о ней
const TAB_ICONS = {
  club: "static/nav/club.webp",
  map: "static/nav/map.webp",
  bag: "static/nav/bag.webp",
  hero: "static/nav/hero.webp",
};

// Нарисованное убранство справочной: широкая подложка над меню и три
// медали призёров. Лежат в бакете, как и вся остальная графика игры;
// адрес папки приходит в разметке — бакет в коде страницы не пишется,
// все адреса картинок живут в `bot.game.art`.
//
// Грузятся они по тому же правилу, что и значки панели: картинка
// появляется только после успешной загрузки, а до неё и вместо неё
// страница работает сама по себе. У подложки «вместо неё» — пусто, у
// медалей — обычный номер места. Бакет не отвечает — справочная
// открывается и читается, просто без убранства
function clubArt(name) {
  const base = document.body.dataset.ui || "";
  return base ? base + "/" + name : "";
}

const CLUB_ART = {
  top: "club_header.webp",
  1: "rank_1.webp",
  2: "rank_2.webp",
  3: "rank_3.webp",
};

// Приехала ли подложка. Пока нет — её фигуру не показываем вовсе:
// пустая рамка в три к одному над меню хуже, чем ничего
let clubTopReady = false;

function dressClub() {
  const pic = el("club-top-pic");
  // Папки картинок нет — грузить нечего: на стенде сцены и в старой
  // странице из кеша `data-ui` пустой, и пустой `src` увёл бы браузер
  // запрашивать саму страницу вместо картинки
  if (!pic || !document.body.dataset.ui) return;
  pic.addEventListener("load", () => {
    clubTopReady = true;
    // Справочную могли открыть раньше, чем картинка доехала
    paintClubTop();
  });
  pic.src = clubArt(CLUB_ART.top);
}

/** Показать подложку там, где ей место: в справочной и только с картинкой. */
function paintClubTop() {
  const top = el("club-top");
  if (!top) return;
  top.classList.toggle("hidden", !(clubHouse === "info" && clubTopReady));
}

function dressTabs() {
  TABS.forEach((tab) => {
    const where = TAB_ICONS[tab];
    const box = el("tab-" + tab);
    if (!where || !box) return;
    const slot = box.querySelector(".bar-icon");
    if (!slot) return;
    const pic = new Image();
    pic.addEventListener("load", () => {
      pic.className = "bar-pic";
      // Значок — украшение рядом с подписью, и своего имени ему не
      // нужно: подпись под ним уже всё сказала
      pic.alt = "";
      slot.textContent = "";
      slot.appendChild(pic);
    });
    pic.src = where;
  });
}

// Сколько места занимает панель на самом деле. Нижний отступ страницы
// считается от этого числа: иначе он живёт своей жизнью, и однажды
// панель накрывает последнюю строку списка
function fitBar() {
  const bar = el("bar");
  if (!bar || bar.classList.contains("hidden")) return;
  const high = Math.round(bar.getBoundingClientRect().height);
  if (high > 0) {
    document.documentElement.style.setProperty("--bar-h", high + "px");
  }
}

function showTab(name) {
  SCREENS.forEach((screen) => {
    el(screen).classList.toggle("hidden", screen !== name);
  });
  const lit = litTab(name);
  TABS.forEach((tab) => {
    const box = el("tab-" + tab);
    const here = tab === lit;
    box.classList.toggle("active", here);
    // Класса мало: экранному диктору нужно сказать словами, где
    // человек сейчас стоит, а подсветку он не видит
    if (here) box.setAttribute("aria-current", "page");
    else box.removeAttribute("aria-current");
  });
  el("topup").classList.add("hidden");
  lastTab = name;
  window.scrollTo(0, 0);
  // На этих двух экранах живут уровень и свободные очки: заходим — сверяемся
  if (name === "hero" || name === "bag") catchUp();
  // Прилавок у каждой лавки свой — перечитываем при каждом заходе.
  // Комиссионка живёт на том же экране, но это другой дом: её полка
  // приходит своей ручкой, и грузить поверх неё лавку нельзя
  if (name === "shop") {
    if (shopSection === "market") pickShopSection("market");
    else loadShop();
  }
  if (name === "workshop") loadWorkshop();
  if (name === "hospital") loadHospital();
  if (name === "insurance") loadInsurance();
  // Часы тренировки идут, только пока на зал смотрят
  if (name === "gym") loadGym();
  else stopGymClock();
  if (name === "bank") loadBank();
  if (name === "hr") loadHr();
  // Часы билета идут, только пока на экзамен смотрят: ушёл с экрана —
  // время всё равно течёт, его держит сервер, а стрелки рисовать некому
  if (name === "school") loadSchool();
  else stopExamClock();
  if (name === "police") loadPolice();
  // Особняк перечитываем при каждом заходе: заявки, чины и сейф
  // меняются чужими руками
  if (name === "mafia") loadMafia();
  // И подъезд тоже: квартиры снимают и освобождают без нас
  if (name === "flats") loadFlats();
  // Почта: посылки кладут и забирают чужими руками
  if (name === "post") loadPost();
  // Бар: у бармена могло появиться дело, пока нас не было
  if (name === "tavern") loadBar();
  // Учёба: занятие могло кончиться, пока на неё не смотрели.
  // Часы занятия идут, только пока экран открыт — время всё равно
  // считает сервер, а стрелки рисовать некому
  if (name === "study") loadStudy();
  else stopStudyClock();
  // Война: пока на карту войны смотрят — опрашиваем, ушли — молчим
  if (name === "turf") {
    loadTurf();
    armTurfPoll(10000);
  } else stopTurfPoll();
  // Соседи и драки: то же самое, и по той же причине — драка идёт без
  // нас, и узнать о ней можно только спросив
  if (name === "crowd") {
    loadCrowd();
    armCrowdPoll(10000);
  } else stopCrowdPoll();
  // Администрация: фаза цикла могла смениться, пока на неё не смотрели
  if (name === "elections") loadElections();
  // Тюрьма: сроки идут и без нас, но стрелки рисуем, только пока на
  // них смотрят. Ушёл с экрана — часы гасим
  if (name === "prison") loadPrison();
  else stopPrisonClock();
  // Арена: круги идут по часам, и пока на неё смотрят — спрашиваем
  // сервер, не пора ли следующий
  if (name === "arena") {
    loadArena();
    armArenaPoll();
  } else stopArenaPoll();
  // Салон и гараж: машины берут и сдают чужими руками — в гараже три
  // места, и занять их могли, пока мы шли
  if (name === "cars") loadCars();
  // Общежитие: комната могла запереться, пока в него не заходили —
  // учёба кончается и без нас
  if (name === "dorm") loadDorm();
  // АЗС: колонки общие на город, и занять их могли, пока мы ехали.
  // Ушли с экрана — часы колонок гасим: тикать им в пустоту незачем
  if (name === "charge") loadCharge();
  else stopChargeClock();
  // Школа: ведомость растёт в боях, и к ней возвращаются после них —
  // спрашиваем на каждый заход
  if (name === "dojo") loadDojo();
  // Мойка: номера машин могли смениться в другом доме — у угнанной
  // меняется хозяин, а с ним и то, что показывать
  if (name === "wash") loadWash();
  // Суд: дела заводит город, и к открытию экрана их могло прибавиться
  if (name === "court") loadCourt();
  // Станция: рейд идёт на сервере, и за его правдой ходят на каждый
  // заход — сам по себе экран ничего не считает
  if (name === "blackout") {
    loadBlackout();
    watchStation();
  } else {
    stopWatchingStation();
  }
  // Казино: партия идёт по серверным часам и без нас. Пока экран
  // открыт, снимок спрашивается сам; ушли — опрос снимаем, иначе он
  // продолжал бы будить сервер из чужого дома
  if (name === "casino") {
    loadCasino();
    watchCasino();
  } else {
    stopWatchingCasino();
    // Ушёл с экрана — встал из-за стола. Хоть в рейд, хоть на карту,
    // хоть в соседний дом: место за четырьмя стульями держать за тем,
    // кто на него не смотрит, значит занимать его зря
    leaveCasinoTable();
  }
  // Полка образов: кредитов могло стать больше или меньше, а образ —
  // купиться в другом доме того же пола
  if (name === "barber") loadBarber();
  // Ключи при бойце: лежат они в инвентаре, вместе со всем, что боец
  // носит с собой. Машина могла кончиться арендой, пока туда не
  // заглядывали, — спрашиваем на каждый заход
  if (name === "bag") loadKeys();
  // Часы смены идут, только пока на работу смотрят
  if (name === "work") loadWork();
  else stopWorkClock();
  // Кнопка «Работа» встаёт в шапку того дома, что сейчас открыт
  paintWorkEntry(name);
  // А рядом с ней — «Рейд», если в этом доме он идёт. Дверь дома может
  // вести не к рейду: на полигоне она ведёт на занятия, и без этой
  // кнопки штурм пришлось бы искать во вкладке «Клуб»
  paintRaidEntry(name);
  // Стол на рынке общий: пока на него смотрят — опрашиваем, ушли — молчим
  if (name === "trade") startTradeWatch();
  else stopTradeWatch();
  if (name === "map") loadMap();
  // Часы рейда идут, только пока на карту смотрят
  if (name === "map") startRaidClock();
  else stopRaidClock();
  if (name === "club" && !clubData) loadClub();
  if (name === "magic" && !magicData) loadMagic();
  // Заходим на экран клуба — раздел пересобирается под здешний дом
  if (name === "club") pickClubSection(clubSection);
  // Ринг опрашиваем, только пока на него смотрят и только там, где
  // дерутся: ушли со вкладки или стоите в аптеке — молчим
  if (name === "club" && clubHouse === "club" && canFightHere()) {
    startWatchingFights();
  } else {
    stopWatchingFights();
  }
}

// Касса — не вкладка, а лист поверх экрана: в панель она не попадает
function showTopUp() {
  SCREENS.forEach((screen) => el(screen).classList.add("hidden"));
  el("topup").classList.remove("hidden");
  window.scrollTo(0, 0);
  loadTopUp();
}

// ---------- карта города ----------
//
// Дома — кнопки поверх картинки. Класть их по размеру окна нельзя:
// картинка показывается целиком (`object-fit: contain`), и на экране с
// другим соотношением сторон сверху и снизу появляются поля. Поэтому
// каждый раз меряем, куда картинка легла на самом деле, и от этого
// прямоугольника и считаем.

let mapData = null;
let mapShown = "";  // какой район открыт: смотреть можно любой
let mapWas = "";    // где боец стоял в прошлый раз — чтобы идти за ним
let roadTimer = null;

async function loadMap() {
  try {
    const response = await fetch("api/map", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Карта не открылась.");
    renderMap(await response.json());
  } catch (error) {
    popup("Карта", error.message);
  }
}

function renderMap(data) {
  mapData = data;
  // Пришли на карту — показываем тот район, где стоим. Дальше человек
  // листает сам, и его выбор не сбрасывается каждым обновлением. Но
  // когда боец сам перешёл в другой район, карта идёт за ним: иначе
  // после дороги он стоит на одной карте, а смотрит на другую
  if (
    !mapShown
    || !data.districts.some((one) => one.code === mapShown)
    || (data.district && data.district !== mapWas)
  ) {
    mapShown = data.district || data.districts[0].code;
  }
  mapWas = data.district || "";
  paintDistrict();
  paintRoad();
  paintTurfBand();
  paintCrowdChip();
  paintCarsChip();
}

// ---------- война за территории на карте ----------
//
// Точку берут ногами, и карта — единственный экран, с которого это
// делают. Под каждой точкой висит флажок с владельцем, а тому, кто до
// точки дошёл, снизу выезжает плашка с кнопкой сбора.

function turfOnMap() {
  return (mapData && mapData.turf) || { spots: {}, here: null };
}

// Видна ли плашка под ногами. В пути — нет: боец ещё числится у старого
// дома, и кнопка сбора под ногами уходящего была бы обманом
function turfBandShown() {
  const going = Boolean(mapData && mapData.road && mapData.road.going);
  return Boolean(turfOnMap().here) && !going;
}

function paintTurfBand() {
  const box = el("map-turf");
  box.textContent = "";
  const band = turfBandShown() ? turfOnMap().here : null;
  box.classList.toggle("hidden", !band);
  if (!band) return;

  // Чип в углу: жетон владельца и кнопка. Названия и дохода тут нет
  // нарочно — дом, у двери которого стоишь, подписан на самой карте, а
  // плашка висит поверх города: чем она меньше, тем меньше закрывает
  const head = document.createElement("p");
  head.className = "turf-band-head";
  if (band.badge) {
    const badge = picture(band.badge, band.owner, "");
    badge.className = "band-badge";
    head.appendChild(badge);
  } else {
    head.appendChild(document.createTextNode(band.mark));
  }
  box.appendChild(head);

  if (!band.button) {
    // Кнопки нет — вместо неё причина: ради неё плашка и становится
    // шире жетона
    const said = document.createElement("p");
    said.className = "turf-band-note";
    said.textContent = band.text;
    box.appendChild(said);
    return;
  }
  const go = document.createElement("button");
  go.type = "button";
  go.className = "btn band-go";
  go.id = "turf-call";
  // Слово на кнопке приходит с сервера: захват, задержание, охрана.
  // Нажатие открывает экран точки, а не начинает бой — драку выбирают
  // там, где видно, кто на точке стоит
  go.textContent = band.button === "arrest" || band.button === "free"
    ? "🚔 " + band.title
    : band.button === "seize" ? "🚩 " + band.title
    : band.button === "guard" ? "🛡 " + band.title
    : band.title || "Открыть";
  go.addEventListener("click", () => openTurf("map"));
  box.appendChild(go);
}

function shownDistrict() {
  return mapData.districts.find((one) => one.code === mapShown);
}

// Карты, которые не доехали. Помнить их приходится по той же причине,
// что и виды изнутри: за упавшую картинку браузер второй раз не
// возьмётся, а район перерисовывается на каждом шаге по городу
const brokenMaps = new Set();

function paintDistrict() {
  const district = shownDistrict();
  if (!district) return;
  const pic = el("map-pic");
  if (pic.getAttribute("src") !== district.image) pic.src = district.image;
  pic.alt = "Район: " + district.title;
  showBlankMap(district);
  placeZones();
  placeArrows();
}

// Вместо битой картинки — имя района словами. Ходить это не мешает:
// двери лежат поверх рамки и считаются от неё, а не от картинки
function showBlankMap(district) {
  const gone = brokenMaps.has(district.image);
  // Не `hidden`: холст с домами ложится по рамке самой картинки, и
  // убери её из вёрстки — двери поедут следом. Поэтому картинка
  // остаётся на месте, её просто не видно
  el("map-pic").classList.toggle("blank", gone);
  const note = el("map-blank");
  note.classList.toggle("hidden", !gone);
  if (gone) note.textContent = district.title + ": карта не загрузилась";
}

el("map-pic").addEventListener("error", () => {
  brokenMaps.add(el("map-pic").getAttribute("src"));
  if (mapData) paintDistrict();
});

// Стрелки в соседние районы. Города целиком не видно, и без них шесть
// карт остаются шестью картинками: по ним и понятно, что это один город.
const ARROW_SIGNS = { up: "▲", down: "▼", left: "◀", right: "▶" };

function placeArrows() {
  const box = el("map-arrows");
  box.textContent = "";
  const district = shownDistrict();
  if (!district) return;
  Object.entries(district.around || {}).forEach(([side, code]) => {
    const to = mapData.districts.find((one) => one.code === code);
    if (!to) return;
    const arrow = document.createElement("button");
    arrow.type = "button";
    arrow.className = "map-arrow " + side;
    arrow.dataset.side = side;
    arrow.dataset.to = code;
    arrow.title = to.title;
    arrow.setAttribute("aria-label", "Смотреть район: " + to.title);
    arrow.textContent = ARROW_SIGNS[side] || "•";
    arrow.addEventListener("click", () => {
      mapShown = code;
      paintDistrict();
    });
    box.appendChild(arrow);
  });
}

// Дома рисуются поверх карты одним SVG. Так вышло проще и точнее, чем
// считать поля руками: `preserveAspectRatio="xMidYMid meet"` вписывает
// холст ровно так же, как `object-fit: contain` вписывает картинку, —
// значит, координаты силуэтов совпадают с домами на рисунке при любом
// экране. Нажатие ловит сам многоугольник, а не рамка вокруг него.
const MAP_W = 941;
const MAP_H = 1672;
// Целятся в дверь, а она на карте с ноготь. Поэтому касание ловит не
// сама дверь, а рамка вокруг неё с запасом, — её присылает сервер.
// Подсветка при этом остаётся ровно на двери: расширение невидимо

// Просвет между порогом двери и верхом подписи, в единицах карты.
// Подпись выровнена по верхнему краю (`hanging`), а не по базовой линии:
// иначе отступ пришлось бы считать от высоты букв. Просвета всё равно
// берём с запасом: обводка подписи и значок «здесь» вылезают вверх за
// её край, и без запаса они цепляют порог
const SIGN_DROP = 34;

function svgNode(name, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", name);
  Object.entries(attrs || {}).forEach(([key, value]) => {
    node.setAttribute(key, value);
  });
  return node;
}

function pointsOf(polygon) {
  return polygon.map(([x, y]) => x * MAP_W + "," + y * MAP_H).join(" ");
}

function placeZones() {
  const district = shownDistrict();
  const box = el("map-zones");
  box.textContent = "";
  if (!district) return;

  const canvas = svgNode("svg", {
    viewBox: "0 0 " + MAP_W + " " + MAP_H,
    preserveAspectRatio: "xMidYMid meet",
    class: "map-svg",
  });
  district.places.forEach((place) => canvas.appendChild(houseShape(place)));
  box.appendChild(canvas);
  // Подписи двигаем, когда холст уже в странице: до этого их нечем мерить
  canvas.querySelectorAll(".zone-sign").forEach(fitSign);
}

// Подпись стоит под серединой двери и шире её. У двери с краю карты она
// уезжает за рамку: в жилом квартале четыре дома по углам, и два из них
// стоят почти у самого края. Поэтому подпись поджимаем внутрь картинки.
//
// Ширину спрашиваем у браузера. Когда карта ещё не на экране, холст
// ничего не меряет и отвечает нулём — тогда прикидываем по числу букв.
const SIGN_EDGE = 16;   // поле от края картинки
const SIGN_CHAR = 21;   // ширина буквы на глаз: 38 пикселей жирным
// Жетон владельца у названия: сторона и просвет до первой буквы
const BADGE_SIZE = 40;
const BADGE_GAP = 8;

function fitSign(sign) {
  const measured = sign.getComputedTextLength ? sign.getComputedTextLength() : 0;
  const half = (measured || sign.textContent.length * SIGN_CHAR) / 2;
  const badge = sign.parentNode
    ? sign.parentNode.querySelector(".zone-badge")
    : null;
  // Жетон висит слева от подписи, и середину делят они вдвоём: иначе
  // название уезжало бы от двери на полжетона
  const shift = badge ? (BADGE_SIZE + BADGE_GAP) / 2 : 0;
  const middle = Number(sign.dataset.base || sign.getAttribute("x")) + shift;
  const left = SIGN_EDGE + half + shift * 2;
  const right = MAP_W - SIGN_EDGE - half;
  if (left > right) return;  // подпись шире карты — двигать её некуда
  const x = Math.min(Math.max(middle, left), right);
  sign.setAttribute("x", x);
  if (badge) badge.setAttribute("x", x - half - BADGE_GAP - BADGE_SIZE);
}

// Жетон владельца у названия дома. Место ему найдёт `fitSign`, когда
// подпись уже на холсте и её есть чем мерить
function houseBadge(held, top) {
  const badge = svgNode("image", {
    x: 0,
    y: top - 4,
    width: BADGE_SIZE,
    height: BADGE_SIZE,
    class: "zone-badge",
    href: held.badge,
    preserveAspectRatio: "xMidYMid meet",
  });
  // Старым webkit нужен xlink, новым хватает href: ставим оба
  badge.setAttributeNS(
    "http://www.w3.org/1999/xlink", "xlink:href", held.badge
  );
  // Не доехал — возвращаем значок словом: без него не понять, что дом
  // вообще держат
  badge.addEventListener("error", () => {
    const sign = badge.parentNode
      ? badge.parentNode.querySelector(".zone-sign")
      : null;
    badge.remove();
    if (!sign || sign.textContent.indexOf(held.mark) >= 0) return;
    sign.textContent = sign.textContent.replace(
      /^(📍 )?/, (pin) => (pin || "") + held.mark + " "
    );
    fitSign(sign);
  });
  return badge;
}

function houseShape(place) {
  const group = svgNode("g", {
    class: "zone-house" + (place.here ? " here" : "") + (place.works ? "" : " soon"),
    role: "button",
    tabindex: "0",
    "aria-label": place.title,
  });
  group.dataset.code = place.code;

  // Невидимая рамка под палец. Она и ловит нажатие
  group.appendChild(svgNode("rect", {
    x: place.touch.x * MAP_W,
    y: place.touch.y * MAP_H,
    width: place.touch.w * MAP_W,
    height: place.touch.h * MAP_H,
    rx: 12,
    class: "zone-touch",
  }));
  // Видимая подсветка — ровно по двери, как она нарисована
  group.appendChild(svgNode("polygon", {
    points: pointsOf(place.entrance),
    class: "zone-line",
  }));

  // Подпись под дверью. Над ней нельзя: там на рисунке нарисована
  // настоящая вывеска дома, и наша ложится прямо на неё
  // Отметка войны — перед названием. У семьи и у службы это их
  // нарисованный жетон: по шляпе не видно, какая именно семья держит
  // дом, а по знаку видно. У ничьего дома жетона нет — там кружок
  // словом: городская охрана не фракция, и своего знака у неё нет
  const held = (turfOnMap().spots || {})[place.code];
  const middle = (place.zone.x + place.zone.w / 2) * MAP_W;
  const top = (place.zone.y + place.zone.h) * MAP_H + SIGN_DROP;
  const sign = svgNode("text", {
    x: middle,
    y: top,
    class: "zone-sign" + (held && held.mine ? " ours" : ""),
    "text-anchor": "middle",
    "dominant-baseline": "hanging",
  });
  sign.dataset.base = String(middle);
  // Патруль — значком перед названием: по карте видно, где сейчас
  // стоят городские, и разыскиваемый прокладывает дорогу мимо
  const patrolled = (mapData && mapData.patrols || {})[place.code] != null;
  sign.textContent = (place.here ? "📍 " : "")
    + (patrolled ? "🚔 " : "")
    + (held && !held.badge ? held.mark + " " : "") + place.title;
  if (held && held.badge) group.appendChild(houseBadge(held, top));
  group.appendChild(sign);

  // Под вывеской казино — отсчёт рейда: подвал открыт не всегда, и
  // единственное место, где это видно заранее, — карта
  if ((place.services || []).includes("raid")) {
    const plate = raidPlate(place);
    if (plate) group.appendChild(plate);
  }
  const enter = () => enterHouse(place);
  group.addEventListener("click", enter);
  group.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") enter();
  });
  return group;
}

// ---------- отсчёт рейда на карте ----------
//
// Плашка под вывеской казино: синяя за час до окна, жёлтая пока подвал
// открыт, зелёная тому, кто своё уже взял. Живёт в том же холсте, что и
// подписи, — значит, растёт вместе с картой и стоит там же на любом экране.
const PLATE_W = 500;
const PLATE_DROP = 54;  // просвет между подписью дома и плашкой
const PLATE_LINE = 46;  // высота строки внутри плашки
const PLATE_PAD = 14;   // поля сверху и снизу

function plateClock(seconds) {
  const parts = [
    Math.floor(seconds / 3600),
    Math.floor(seconds / 60) % 60,
    seconds % 60,
  ];
  return parts.map((one) => String(one).padStart(2, "0")).join(":");
}

function raidPlate(place) {
  // Плашка своя у каждого рейдового дома: расписания у казино и стадиона
  // разные, и общая показала бы под одной вывеской часы другой
  const raid = ((mapData && mapData.raids) || {})[place.code] || {};
  if (!raid.state) return null;

  const lines = raid.state === "done" ? 1 : 2;
  const middle = (place.zone.x + place.zone.w / 2) * MAP_W;
  const top = (place.zone.y + place.zone.h) * MAP_H + SIGN_DROP + PLATE_DROP;
  const height = PLATE_PAD * 2 + lines * PLATE_LINE;
  // Строки стоят от середины плашки, а не от её верха: так и одна
  // строка, и две лежат в боксе ровно посередине
  const centre = top + height / 2;

  const plate = svgNode("g", { class: "zone-plate " + raid.state });
  plate.appendChild(svgNode("rect", {
    x: middle - PLATE_W / 2,
    y: top,
    width: PLATE_W,
    height: height,
    rx: 18,
    class: "plate-box",
  }));

  const word = svgNode("text", {
    x: middle,
    y: lines > 1 ? centre - PLATE_LINE / 2 : centre,
    class: "plate-word",
    "text-anchor": "middle",
    "dominant-baseline": "central",
  });
  word.textContent = raid.text;
  plate.appendChild(word);

  if (lines > 1) {
    const clock = svgNode("text", {
      x: middle,
      y: centre + PLATE_LINE / 2,
      // Часы у каждого дома свои: id с кодом дома, иначе две плашки
      // спорили бы за один узел и тикала бы только первая
      id: "raid-clock-" + place.code,
      class: "plate-clock",
      "text-anchor": "middle",
      "dominant-baseline": "central",
    });
    clock.textContent = plateClock(raid.seconds_left);
    plate.appendChild(clock);
  }
  // Сколько места заняла плашка: под казино за ней встаёт ещё флажок
  // войны, и ему надо знать, с какой высоты начинать
  return plate;
}

let raidClockTimer = null;

function startRaidClock() {
  if (raidClockTimer) return;
  raidClockTimer = setInterval(tickRaidClock, 1000);
}

function stopRaidClock() {
  if (!raidClockTimer) return;
  clearInterval(raidClockTimer);
  raidClockTimer = null;
}

function tickRaidClock() {
  // Плашек столько, сколько рейдовых домов: тикают все, и у каждой свой
  // счётчик на карте
  const plates = (mapData && mapData.raids) || {};
  for (const house of Object.keys(plates)) {
    const raid = plates[house];
    if (!raid || !raid.state || raid.state === "done") continue;
    raid.seconds_left -= 1;
    if (raid.seconds_left <= 0) {
      // Время вышло: что теперь с рейдом, знает сервер — спрашиваем его,
      // а не переписываем плашку сами
      loadMap();
      return;
    }
    const shown = el("raid-clock-" + house);
    if (shown) shown.textContent = plateClock(raid.seconds_left);
  }
}

/** Что открывает дом, если боец уже в нём. */
const HOUSE_SCREENS = {
  fight: () => openClub(),
  raid: (place) => openRaidHouse(place && place.code),
  weapons: () => openShop(),
  clothes: () => openShop(),
  potions: () => openShop(),
  fan: () => openShop(),
  jewel: () => openShop(),
  premium: () => showTab("magic"),
  market: () => {
    pickShopSection("market");
    showTab("shop");
  },
  repair: () => openWorkshop(),
  heal: () => showTab("hospital"),
  trade: () => showTab("trade"),
  insurance: () => showTab("insurance"),
  train: () => showTab("gym"),
  bank: () => showTab("bank"),
  hire: () => showTab("hr"),
  work: () => showTab("work"),
  estate: () => showTab("flats"),
  post: () => showTab("post"),
  tavern: () => showTab("tavern"),
  study: () => showTab("study"),
  vote: () => showTab("elections"),
  blackout: () => showTab("blackout"),
  casino: () => openCasino(),
  school: () => showTab("school"),
  police: () => showTab("police"),
  mafia: () => showTab("mafia"),
  prison: () => openPrison(),
  arena: () => openArena(),
  cars: () => openCars(),
  // Рынок открывает тот же экран, что салон и гаражи: машина везде
  // рисуется одинаково, а дом подставляет свою полку
  used_cars: () => openCars(),
  dorm: () => openDorm(),
  charge: () => openCharge(),
  dojo: () => openDojo(),
  looks: () => openBarber(),
  wash: () => openWash(),
  court: () => openCourt(),
};

// Дом, за которым услуги ещё нет. Раньше он отвечал всплывашкой, и боец
// оставался на карте — то есть внутрь не попадал вовсе, и вид изнутри
// показать было негде. Теперь у него свой экран: картинка сверху и
// записка о том, чего тут ждать.
function openHouse(place) {
  el("house-title").textContent = place.title;
  el("house-soon").textContent = place.soon
    ? "Скоро здесь появится новая услуга: " + place.soon + "."
    : "Дом пока пустует. Загляни позже.";
  showTab("house");
}

async function enterHouse(place) {
  if (place.here) {
    if (!place.works) {
      openHouse(place);
      return;
    }
    const open = HOUSE_SCREENS[place.services[0]];
    if (open) open(place);
    return;
  }
  if (mapData.road.going) {
    popup("Ты в пути", mapData.road.text);
    return;
  }
  // Согласия не спрашиваем: дорога занимает секунды, и окно «идём?» на
  // каждый шаг превращает город в анкету. Ошиблись домом — дойдите и
  // пойдите дальше, потеряв те же секунды
  // До дома без услуги дойти можно: город не должен выглядеть
  // наполовину нарисованным. Что он пока пуст, скажем уже на месте
  await travelTo(place.code);
}

async function travelTo(code) {
  try {
    const body = await post("api/travel", { to: code });
    renderMap(body.map);
    render(body.card, true);
  } catch (error) {
    popup("Не выйдет", error.message);
  }
}

// Отсчёт дороги — батарейка в углу: клеток ровно столько, сколько
// секунд идти, и каждую секунду загорается ещё одна. Так видно не только
// «сколько осталось», но и сколько уже прошло, — а числом под ней
// написано то же самое, для тех, кому клетки считать неохота.
const ROAD_CELLS_MAX = 12;

function roadClock(left) {
  const minutes = Math.floor(left / 60);
  const seconds = left % 60;
  return String(minutes).padStart(2, "0") + ":" + String(seconds).padStart(2, "0");
}

function stopRoad() {
  if (roadTimer) clearInterval(roadTimer);
  roadTimer = null;
}

function paintRoad() {
  const road = mapData.road;
  const box = el("map-road");
  box.classList.toggle("hidden", !road.going);
  if (!road.going) {
    stopRoad();
    return;
  }

  // Длинная дорога не должна разносить батарейку на пол-экрана: клеток
  // берём не больше дюжины, и тогда одна стоит несколько секунд
  const whole = Math.max(road.seconds || road.seconds_left, 1);
  const cells = Math.min(whole, ROAD_CELLS_MAX);
  const strip = el("road-cells");
  strip.textContent = "";
  const lamps = [];
  for (let i = 0; i < cells; i += 1) {
    const cell = document.createElement("i");
    cell.className = "road-cell";
    strip.appendChild(cell);
    lamps.push(cell);
  }
  box.title = road.text;
  box.setAttribute("aria-label", road.text);

  let left = road.seconds_left;
  const tick = () => {
    const gone = Math.min(Math.max(whole - left, 0), whole);
    const lit = Math.round((gone / whole) * cells);
    lamps.forEach((cell, i) => cell.classList.toggle("on", i < lit));
    el("road-clock").textContent = roadClock(Math.max(left, 0));
    if (left <= 0) {
      stopRoad();
      loadMap();
      catchUp();
      return;
    }
    left -= 1;
  };
  tick();
  stopRoad();
  roadTimer = setInterval(tick, 1000);
}

// Пересчитывать зоны при смене размера не нужно: холст SVG вписывается
// в рамку тем же правилом, что и картинка, и едет вместе с ней сам

// ---------- магазин «Элита» ----------

let magicData = null;

function proCard(pro) {
  const box = document.createElement("section");
  box.className = "thing pro" + (pro.active ? " on" : "");

  const pic = document.createElement("div");
  pic.className = "thing-pic";
  pic.appendChild(slotPicture({ image: pro.image, icon: pro.emoji, title: pro.title },
    pro.emoji));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "thing-body";

  const title = document.createElement("div");
  title.className = "thing-title";
  title.textContent = (pro.badge || pro.emoji) + " " + pro.title;
  body.appendChild(title);

  const price = document.createElement("div");
  price.className = "thing-price" + (pro.free ? " free" : " stars");
  price.textContent = pro.free
    ? "Бесплатно · " + pro.term_text
    : pro.stars + " ⭐ · " + pro.term_text;
  body.appendChild(price);

  if (pro.promo_note) {
    const promo = document.createElement("div");
    promo.className = "thing-promo";
    promo.textContent = pro.promo_note;
    body.appendChild(promo);
  }

  if (pro.active) {
    const left = document.createElement("div");
    left.className = "thing-have";
    left.textContent = "✔ Подписка активна — осталось " + pro.left_text;
    body.appendChild(left);
  }

  const label = document.createElement("div");
  label.className = "thing-label";
  label.textContent = "Что даёт";
  body.appendChild(label);

  const gains = document.createElement("ul");
  gains.className = "thing-gain";
  pro.benefits.forEach((line) => {
    const li = document.createElement("li");
    li.textContent = line;
    gains.appendChild(li);
  });
  body.appendChild(gains);

  // Оговорка под списком бывает пустой: трём строкам она не нужна, а
  // пустая строка под ними читается как обрыв
  if (pro.note) {
    const note = document.createElement("div");
    note.className = "thing-note";
    note.textContent = pro.note;
    body.appendChild(note);
  }

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  // Бесплатная неделя — разовый вход, а не способ продления: забрал один
  // раз, дальше кнопка всегда ведёт в счёт.
  const text = pro.free
    ? "Забрать бесплатно"
    : (pro.active ? "Продлить · " : "Оформить · ") + pro.stars + " ⭐";
  buttons.appendChild(button(text, { onClick: () => takePro(pro) }));
  body.appendChild(buttons);

  box.appendChild(body);
  return box;
}

function renderMagic(data) {
  magicData = data;
  el("magic-note").textContent =
    "Товары здесь берут за звёзды Telegram — кредиты тут не в ходу. "
    + "Купленное падает в инвентарь.";
  // Подписка стоит первой и никуда не девается: прилавок может быть пуст,
  // а она — нет.
  const head = el("pro-card");
  head.textContent = "";
  // Ступеней две, и они идут подряд, младшая первой. Одиночный ключ
  // остаётся запасным: страница старше ответа сервера не бывает, но
  // ответ старше страницы — бывает
  const tiers = data.tiers && data.tiers.length ? data.tiers : [data.pro];
  tiers.forEach((tier) => {
    if (tier) head.appendChild(proCard(tier));
  });
  el("magic-empty").classList.toggle("hidden", data.items.length > 0);

  const list = el("magic-list");
  list.textContent = "";
  data.items.forEach((item) => list.appendChild(thingCard(item, 0, true)));
}

async function takePro(pro) {
  if (busy) return;
  // Бесплатную забираем прямо здесь, платную — через счёт Telegram
  if (!pro.free) {
    await buyRelic({ code: pro.code || "month", title: pro.title, kind: "pro" });
    return;
  }
  busy = true;
  try {
    const data = await post("api/pro", {});
    render(data.card, true);
    renderMagic(data.magic);
    haptic((feedback) => feedback.notificationOccurred("success"));
    const got = data.pro;
    popup(
      (pro.badge || "💎") + " " + pro.title,
      (got.renewed ? "Подписка продлена на " : "Подписка на ") + got.days + " дней."
    );
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// ---------- промокод ----------
//
// Поле стоит пустым и ничего не подсказывает: код называют снаружи
// игры, и подбирать его перебором по прилавку нельзя. Что код даёт и
// действует ли он — решает сервер; страница только относит слово.

const PROMO_HINT = "Получил код — введи его здесь. Один код на бойца.";

function promoSay(text, kind) {
  const note = el("promo-note");
  if (!note) return;
  note.textContent = text;
  note.classList.toggle("bad", kind === "bad");
  note.classList.toggle("good", kind === "good");
}

async function sendPromo() {
  if (busy) return;
  const field = el("promo-input");
  const typed = (field && field.value) || "";
  if (!typed.trim()) {
    promoSay("Введи промокод — поле пустое.", "bad");
    return;
  }
  busy = true;
  if (field) field.disabled = true;
  try {
    const data = await post("api/promo", { code: typed });
    render(data.card, true);
    renderMagic(data.magic);
    haptic((feedback) => feedback.notificationOccurred("success"));
    const got = data.promo;
    if (field) field.value = "";
    promoSay(
      (got.renewed ? "Код принят: подписка продлена на " : "Код принят: ")
      + got.term + " " + got.title + ".",
      "good"
    );
    popup(
      "🎟 " + got.code,
      (got.renewed ? got.title + " продлён на " : got.title + " на ")
      + got.term + "."
    );
  } catch (error) {
    promoSay(error.message, "bad");
    haptic((feedback) => feedback.notificationOccurred("error"));
  } finally {
    busy = false;
    if (field) field.disabled = false;
  }
}

async function loadMagic() {
  try {
    const response = await fetch("api/magic", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Магазин «Элита» закрыт.");
    renderMagic(await response.json());
  } catch (error) {
    el("magic-note").textContent = error.message;
  }
}

async function buyRelic(item) {
  if (busy) return;
  busy = true;
  try {
    const data = await post("api/invoice", {
      code: item.code,
      kind: item.kind === "pro" ? "pro" : "relic",
    });
    if (!tg || !tg.openInvoice) {
      popup("Оплата", "Счёт открывается только в Telegram.");
      return;
    }
    tg.openInvoice(data.link, (status) => {
      if (status === "paid") {
        // Товар выдаёт бот, когда Telegram подтвердит списание, — здесь
        // просто перечитываем карточку и прилавок.
        magicData = null;
        refresh();
        loadMagic();
        popup(
          "✨ " + item.title,
          item.kind === "pro"
            ? "Оплачено. Подписка уже действует."
            : "Оплачено. Вещь ждёт в инвентаре."
        );
      } else if (status === "failed") {
        popup("Не вышло", "Telegram не принял оплату.");
      }
    });
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// ---------- бойцовский клуб ----------

let clubData = null;

/** Строка бойца в списке.
 *
 * `open` — что делает нажатие на всю строку. Задан: строка становится
 * настоящей кнопкой, и отдельного значка внутри нет — две цели на
 * одной строке заставляли целиться, а на телефоне это проигрышная
 * игра. Не задан: строка остаётся блоком со значком, как и была, —
 * так ходит поиск статистики, где нажатие на строку означает другое
 * (открыть чужую историю), и значок там единственный путь в карточку.
 */
function fighterRow(fighter, open) {
  const box = document.createElement(open ? "button" : "div");
  box.className =
    "fighter" + (fighter.is_self ? " me" : "") + (open ? " fighter-pick" : "");
  if (open) {
    box.type = "button";
    // Диктору нужно название целиком: «Марла, 7 уровень» понятнее, чем
    // «кнопка» над россыпью значков и цифр
    box.setAttribute(
      "aria-label",
      "Карточка бойца " + fighter.nickname + ", " + fighter.level + " уровень"
    );
    box.addEventListener("click", () => {
      haptic((feedback) => feedback.selectionChanged());
      open(fighter);
    });
  }

  // Место в рейтинге считает сервер: на второй странице первая строка —
  // это пятьдесят первое место, и страница, считающая места сама,
  // написала бы там единицу. Ноль — строка не из рейтинга, а из поиска
  if (fighter.place) {
    const place = document.createElement("span");
    place.className = "fighter-place";
    place.textContent = fighter.place;
    box.appendChild(place);
  }

  const face = document.createElement("span");
  face.className = "fighter-class";
  face.textContent = fighter.fclass.emoji;

  const name = document.createElement("span");
  name.className = "fighter-name";
  // Порядок знаков в строке один на весь город: класс, знак мафии, знак
  // клана, ник, премиум, уровень
  name.textContent = fighter.pro
    ? fighter.nickname + " " + (fighter.badge || "💎")
    : fighter.nickname;

  const level = document.createElement("span");
  level.className = "fighter-level";
  level.textContent = "[" + fighter.level + "]";

  // Значок нужен только там, где нажатие на строку занято другим
  // делом. Кнопка внутри кнопки — невалидная вёрстка, и целиться в
  // неё пальцем всё равно никто не хотел
  const parts = [
    face,
    ...clanMarks(fighter.clan),
    ...serviceMarks(fighter.service),
    name,
    level,
  ];
  if (!open) parts.push(cardInfoButton(fighter));
  box.append(...parts);

  // ELO справа, у самого края: по нему список отсортирован, и прятать
  // число, которое и решает порядок, было бы странно
  if (typeof fighter.rating === "number") {
    const elo = document.createElement("span");
    elo.className = "fighter-elo";
    elo.textContent = num(fighter.rating);
    elo.title = "Рейтинг ELO";
    box.appendChild(elo);
  }
  return box;
}

function raidScore(record) {
  // «4 / 10» — побед из походов. Одним числом здесь не обойтись: рейд
  // проигрывают отрядом, и десять заходов с четырьмя победами говорят о
  // бойце совсем не то же, что четыре захода с четырьмя
  return num(record.raid_wins) + " / " + num(record.raid_fights);
}

function sheetRows(pairs) {
  const list = document.createElement("ul");
  list.className = "rows";
  pairs.forEach(([label, value]) => list.appendChild(row(label, value)));
  return list;
}

function sheetDoll(card) {
  // Аватар и слоты — то же, что на карточке, только помельче
  const doll = document.createElement("section");
  doll.className = "doll sheet-doll";

  const left = document.createElement("div");
  left.className = "slots";
  const avatar = document.createElement("div");
  avatar.className = "avatar";
  const right = document.createElement("div");
  right.className = "slots";

  renderSlots(left, card.slots.left, false);
  renderSlots(right, card.slots.right, false);
  paintAvatar(avatar, card, false);

  doll.append(left, avatar, right);
  return doll;
}

function sheetHealth(hp) {
  const box = document.createElement("div");
  box.className = "hp sheet-hp " + (hp.color || "green");

  const fill = document.createElement("div");
  fill.className = "hp-fill";
  fill.style.width = Math.max(0, Math.min(100, hp.percent)) + "%";

  const text = document.createElement("div");
  text.className = "hp-text";
  text.textContent = num(Math.floor(hp.current)) + " / " + num(hp.max);

  box.append(fill, text);
  return box;
}

function fighterCard(card) {
  const box = document.createDocumentFragment();
  box.appendChild(sheetDoll(card));

  // Здоровье — первое, что хотят знать о чужом бойце: цел он или
  // отлёживается. Под шкалой не «готов к бою» — это и так видно по самой
  // шкале, — а в клубе ли он сейчас: вызывать ушедшего некому
  if (card.hp) {
    box.appendChild(sheetHealth(card.hp));
    const note = document.createElement("p");
    note.className = "hp-note sheet-hp-note";
    if (card.seen && card.seen.online) note.classList.add("online");
    note.textContent = (card.seen && card.seen.text) || "";
    // Сколько ему до строя — единственное, чего по шкале не понять
    if (card.hp.ready_in_text) {
      note.textContent += " · в строю через " + card.hp.ready_in_text;
    }
    box.appendChild(note);
  }

  // Где боец сейчас. Вызывать его есть смысл, только если он в клубе, —
  // а по карточке это иначе не понять
  if (card.place) {
    const where = document.createElement("p");
    where.className = "sheet-place";
    where.textContent = card.place.seconds_left
      ? "🚶 В пути до дома «" + card.place.going_to + "» — "
        + card.place.seconds_left + " сек"
      : "📍 " + card.place.title;
    box.appendChild(where);
  }

  // Дальше — то же, что на своём экране бойца: шкала опыта, рейтинг и
  // коробки. Чужого бойца смотрят с тем же вопросом, что и своего, —
  // «кто передо мной и чем он бьёт», — и ответ на него не должен
  // выглядеть вторым способом. Прежде здесь лежала ведомость в сорок
  // строк, от которой свой экран как раз и ушёл
  const sheet = document.createElement("section");
  sheet.className = "hero-sheet sheet-hero";

  if (card.progress) {
    const level = document.createElement("section");
    level.className = "panel xp-panel";
    level.appendChild(experienceBar(card));
    sheet.appendChild(level);
  }

  // Рейтинга может не быть вовсе: городские в лестницу не входят, и
  // строка с чужим числом врала бы про них
  if (card.record && card.record.rating != null) {
    sheet.appendChild(ratingRow(card.record));
  }
  sheet.appendChild(heroBoxes(card));

  const born = document.createElement("p");
  born.className = "hero-born";
  fillBorn(born, card);
  sheet.appendChild(born);

  // Статистика боёв переехала со строки списка сюда: смотреть её идут,
  // уже увидев, кто перед тобой. Кнопка — такая же коробка, как всё
  // над ней: синяя плашка посреди них читалась как чужая
  sheet.appendChild(
    heroGo("📊 Статистика боёв", () => {
      closeSheet();
      // Статистика живёт в справочной, а не в здании клуба: карточку
      // открывают откуда угодно, в том числе с улицы
      openClubInfo();
      pickClubSection("stats");
      loadHistory(card.is_self ? null : card.user_id);
    })
  );

  box.appendChild(sheet);
  return box;
}

/** Коробка-кнопка: подпись слева, уголок справа.
 *
 * Тот же прямоугольник, что у коробок вокруг, — потому и читается как
 * продолжение карточки, а не как плашка, принесённая откуда-то ещё.
 */
function heroGo(label, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "hero-box hero-go";

  const name = document.createElement("span");
  name.className = "hero-head";
  name.textContent = label;

  const sign = document.createElement("span");
  sign.className = "hero-go-sign";
  sign.textContent = "›";

  btn.append(name, sign);
  btn.addEventListener("click", onClick);
  return btn;
}

async function showFighter(fighter) {
  openSheet(
    (fighter.pro
      ? fighter.nickname + " " + (fighter.badge || "💎")
      : fighter.nickname)
      + " [" + fighter.level + "]",
    fighter.fclass.emoji + " " + fighter.fclass.title
  );
  try {
    const response = await fetch("api/card?user_id=" + fighter.user_id, {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Карточка не открылась.");
    const card = await response.json();
    // Боец отряда подписывается так же, как в разделе «Отряд»:
    // звёздами и тем, где он сейчас. Город и класс — это про человека,
    // а у бойца города нет, зато есть звёзды, по которым его и брали.
    // Кнопок хозяина здесь нет нарочно: состав собирают в отряде, где
    // за всплывашкой перерисовывается список
    if (card.squad) {
      el("sheet-title").textContent =
        card.name + " [" + card.level + "] " + starMark(card.stars);
      el("sheet-note").textContent =
        card.fclass.emoji + " " + card.fclass.title + " · " + card.state_text;
    } else if (card.patrol) {
      // У городового не город, а служба: он не живёт в клубе, он в нём
      // работает. И уровень у него не свой — тот, с каким он выйдет
      // против смотрящего
      el("sheet-note").textContent =
        card.fclass.emoji + " " + card.fclass.title + " · Городской патруль VCPD";
    } else {
      el("sheet-note").textContent =
        card.fclass.emoji + " " + card.fclass.title + " · " + card.city;
    }
    el("sheet-list").textContent = "";
    el("sheet-list").appendChild(fighterCard(card));
  } catch (error) {
    el("sheet-note").textContent = error.message;
  }
}

// ---------- бои ----------
//
// Правил здесь нет: страница показывает то, что отдал сервер, и шлёт
// обратно нажатия. Ходы считает тот же движок, что и в ветке, поэтому
// драться можно откуда удобнее — экран и чат ведут один и тот же бой.

let fightsData = null;
// Ответ опроса, который ждёт конца анимации, живёт при самой сцене
// (`ringScene.awaits`): панель перерисуем, как только сцене станет
// нечего доигрывать
let fightsTimer = null;
// Итог прошлого ответа: по нему видно, что бой только что кончился
let fightWasOver = false;
let clubSection = "fights";
// Пока запрос в пути, второй не шлём: иначе двойное нажатие уходит дважды
let fightBusy = false;

function startWatchingFights() {
  if (fightsTimer) return;
  loadFights();
  fightsTimer = setInterval(loadFights, 2000);
}

function stopWatchingFights() {
  if (!fightsTimer) return;
  clearInterval(fightsTimer);
  fightsTimer = null;
  // Ушли с экрана — отсчитывать автобой некому. Ход за него возьмёт
  // страховка сервера, а не забытый таймер закрытой страницы
  autoForget();
}

function pickClubSection(name) {
  const house = CLUB_HOUSES[clubHouse];
  const allowed = clubSections().map(([code]) => code);
  // Рейд открывается только в рейдовом доме, бои — только в клубе.
  // Пришли не с тем разделом (например, вернулись из казино) —
  // показываем здешний
  if (name !== house.start && !allowed.includes(name)) name = house.start;
  clubSection = name;
  ["fights", "battle", "training", "raid", "players", "ladder", "stats"].forEach(
    (section) => {
      el("club-" + section).classList.toggle("hidden", section !== name);
    }
  );
  renderClubSections();
  // Ринг и отряд собираются в клубе. В других домах раздел открывается,
  // но вместо вызовов в нём записка: так видно, что бои есть, просто не
  // здесь, — а кнопки, на которые сервер всё равно ответит отказом, не
  // рисуются вовсе
  const locked =
    ["fights", "battle", "training"].includes(name) && !canFightHere();
  if (locked) sayNoFightsHere(name);
  if (name === "players" && !clubData) loadClub();
  // Рейтинг недели перечитываем всякий раз, а не только впервые: он
  // меняется с каждым боем в городе, и показывать вчерашний при новом
  // открытии вкладки значило бы врать о местах и наградах
  if (name === "ladder") loadLadder();
  if (name === "stats" && !statsData) loadHistory(statsWho);
  // Рейд живёт волнами: пока раздел открыт, спрашиваем состояние
  if (name === "raid") startWatchingRaid();
  else stopWatchingRaid();
  // Групповой бой тоже идёт раундами и без тебя — следим так же
  if (name === "battle" && !locked) startWatchingBattle();
  else stopWatchingBattle();
}

function sayNoFightsHere(name) {
  const note = name + "-note";
  const body = name + "-body";
  el(note).textContent = "";
  const said = document.createElement("p");
  said.className = "club-locked";
  said.textContent = NO_FIGHTS_HERE;
  el(body).textContent = "";
  el(body).appendChild(said);
}

// Один экран обслуживает несколько домов, и дома эти разного рода.
//
// «Справочная» — не дом вовсе: в неё не приходят ногами, её открывает
// кнопка внизу. Там рейтинг и статистика — то, что нужно отовсюду и ни
// к какому месту не привязано. Панорамы и выхода на карту у неё нет:
// показывать вид изнутри у того, во что не входили, не из чего, а
// возвращать на карту того, кто на неё и не уходил, некуда.
//
// Клуб, казино, стадион и часть — настоящие дома: их открывает дверь на
// карте, и только она. Драться можно там, где стоишь, и нигде больше —
// поэтому бои живут в здании, а не под кнопкой.
const CLUB_HOUSES = {
  info: { title: "ℹ️ Информация о клубе", start: "ladder" },
  club: { title: "🥊 Бойцовский клуб", start: "fights" },
  casino: { title: "🎲 Казино", start: "raid" },
  // Второй рейдовый дом. Экран тот же, что у казино, — какой именно
  // рейд в нём собирают, говорит сервер: он смотрит, где боец стоит
  stadium: { title: "🏟 Стадион", start: "raid" },
  // Третий. На полигоне дверь ведёт на занятия — рейд в нём раз в
  // неделю, а кадеты ходят каждый день, — и попадают сюда кнопкой
  // «Рейд» в шапке открытого дома
  military_base: { title: "🎖 Армейская часть", start: "raid" },
};

let clubHouse = "club";

function inRaidHouse() {
  return ((myPlace && myPlace.services) || []).includes("raid");
}

// Драться можно не везде: в аптеке боёв нет, и вкладку «Бои» там
// заменяет записка. Прячем не саму вкладку — человеку полезно видеть,
// что у клуба есть, — а только её содержимое
function canFightHere() {
  return ((myPlace && myPlace.services) || []).includes("fight");
}

const NO_FIGHTS_HERE = "Бои между игроками недоступны в данной локации.";

function clubSections() {
  // В рейдовом доме разделов нет вовсе: там одно дело — рейд. В
  // казино дел два, но переключает их не вкладка, а кнопка «Рейд» в
  // шапке: нажата — рейд, отжата — игорный зал. Две вкладки рядом с
  // той же кнопкой делали одно и то же двумя способами
  if (RAID_HOUSES.includes(clubHouse)) return [];
  // В справочной — то, что смотрят, в клубе — то, что делают. Четыре
  // раздела в одном месте путали одно с другим: бойца звали драться
  // там же, где он читал чужую статистику
  if (clubHouse === "info") {
    // Рейтинг недели первым и по умолчанию: он меняется каждый день и
    // смотрят его чаще остального. Список и статистика — туда, куда
    // идут с вопросом, а не из любопытства
    return [
      ["ladder", "👑 Рейтинг недели"],
      ["players", "Список игроков"],
      ["stats", "Статистика"],
    ];
  }
  return [
    ["fights", "Одиночные бои"],
    ["battle", "Групповые бои"],
    ["training", "Тренировки"],
  ];
}

function openClub() {
  clubHouse = "club";
  showTab("club");
}

/** Справочная клуба: рейтинг и статистика. Её открывает кнопка внизу. */
function openClubInfo() {
  clubHouse = "info";
  showTab("club");
}

// Дома, в которых идут рейды. Экран у них общий, различается только
// вывеска: что именно за рейд, решает сервер по месту бойца
const RAID_HOUSES = ["casino", "stadium", "military_base"];

function openRaidHouse(code) {
  clubHouse = RAID_HOUSES.includes(code) ? code : "casino";
  clubSection = "raid";
  showTab("club");
}

function renderClubSections() {
  const box = el("club-sections");
  box.textContent = "";
  const desk = clubHouse === "info";
  // Переключатель разделов везде один и тот же — сегментированная
  // дорожка: и в справочной на три раздела, и в здании клуба на два.
  // Россыпь пузырьков рядом с ней читалась как другой орган
  // управления, хотя делает ровно то же
  box.classList.add("segments");
  el("club-title").textContent = CLUB_HOUSES[clubHouse].title;
  // Над меню справочной не остаётся ничего: шапка со счётчиком и
  // заголовок уезжают, их место занимает подложка. Заголовок на ней
  // был бы вторым — логотип нарисован в самой картинке. В доме всё
  // наоборот: там шапка нужна, в неё возвращается кнопка на карту
  el("club-title").classList.toggle("hidden", desk);
  el("club-head").classList.toggle("hidden", desk);
  paintClubTop();
  // В справочную не входили — значит, и выходить из неё на карту некуда
  el("club-back").classList.toggle("hidden", desk);
  // А вид изнутри перерисовываем целиком: он зависит и от дома, в
  // котором боец стоит, и от того, справочная перед ним или здание
  paintInterior();
  clubSections().forEach(([code, label]) => {
    box.appendChild(chip(label, clubSection === code, () => pickClubSection(code)));
  });
}

async function loadFights() {
  try {
    const response = await fetch("api/fights", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (response.status === 404) {
      el("fights-note").textContent = "Сначала заведи бойца в личке бота.";
      return;
    }
    if (!response.ok) throw new Error("Ринг не отвечает.");
    renderFights(await response.json());
  } catch (error) {
    el("fights-note").textContent = error.message;
  }
}

async function fightAction(payload) {
  if (fightBusy) return;
  fightBusy = true;
  // Всё, что между поднятым флагом и `finally`, обязано лежать внутри `try`:
  // иначе любой бросок оставляет флаг поднятым, и кнопки замолкают навсегда
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/fight", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const body = await response.json();
    if (!response.ok) {
      popup("Ринг", body.error || "Не вышло.");
      return;
    }
    renderFights(body);
  } catch (error) {
    popup("Ринг", error.message);
  } finally {
    fightBusy = false;
  }
}

let lastTurn = null;

function renderFights(data) {
  // Данные помним всегда — рисуем не всегда: пока сцена доигрывает
  // размен, панель остаётся прежней. Иначе опрос выкладывает итог
  // боя, новую энергию и кнопки следующего хода поверх ещё идущей
  // анимации, и смотреть её уже незачем
  fightsData = data;
  // Сперва подкладываем сцене ходы, и только потом решаем, ждать ли
  // её. Порядок решает всё: опрос приносит и свежий размен, и его
  // итог разом, и до подкладывания раскадровке нечего доигрывать —
  // она скажет «доиграла», а размен так и не покажет
  if (data.duel && ringScene.show && ringScene.show.key === data.duel.id) {
    sceneFeed(ringScene, data.duel.log || [], fightSides(data.duel));
  }
  if (data.duel && scenePlaying(ringScene)) {
    ringScene.awaits = true;
    return;
  }
  ringScene.awaits = false;
  // Новый ход — намётки прошлого сбрасываем: иначе на экран вернётся
  // подсвеченным то, что уже ушло судье
  const turn = data.duel ? data.duel.id + ":" + data.duel.round + ":" + data.duel.turn : null;
  if (turn !== lastTurn) {
    lastTurn = turn;
    turnDraft = { attacks: {}, block: null };
  }
  // Бой доигран — уровень и награда уже записаны: перечитываем карточку
  if (data.duel && data.duel.finished && !fightWasOver) catchUp();
  fightWasOver = Boolean(data.duel && data.duel.finished);
  const body = el("fights-body");
  body.textContent = "";
  if (data.duel) {
    el("fights-note").textContent = "";
    body.appendChild(duelPanel(data));
  } else if (data.challenge) {
    el("fights-note").textContent = "Вызов брошен. Ждём, кто выйдет.";
    body.appendChild(myChallenge(data.challenge));
    if (data.challenges.length) body.appendChild(challengeList(data));
  } else {
    el("fights-note").textContent = data.can_fight
      ? "Брось вызов или прими чужой."
      : "Здоровье не то — сначала отдышись.";
    // Чужие вызовы — над формой: принять готовый бой быстрее, чем
    // собрать свой, и то, что уже ждёт, не должно лежать под
    // длинной формой, до которой ещё докрутить
    if (data.challenges.length) body.appendChild(challengeList(data));
    body.appendChild(openForm(data));
  }
  renderTraining(data);
}

/** Раздел «Тренировки»: Тренер и свои бойцы.
 *
 * Приезжают они тем же ответом, что и ринг, поэтому рисуются здесь, а
 * не своим запросом: состояние у разделов общее — вышел на ринг, и
 * принимать в тренировках уже нечего.
 */
function renderTraining(data) {
  const note = el("training-note");
  const body = el("training-body");
  body.textContent = "";
  if (data.duel) {
    // Ринг у клуба один, и панель боя живёт в «Одиночных боях». Бой
    // начался отсюда — уводим туда же: иначе человек остался бы
    // смотреть на пустой раздел, пока на ринге идёт его бой
    if (clubSection === "training") pickClubSection("fights");
    note.textContent = "Ты на ринге. Тренировка подождёт.";
    return;
  }
  const rows = data.training || [];
  if (!rows.length) {
    note.textContent =
      "Учиться не у кого: Тренер берёт новичков, а бойцов отряда у тебя нет.";
    return;
  }
  note.textContent = "Бои против города: опыт идёт, рейтинг — нет.";
  body.appendChild(trainingList(data));
}

function openForm(data) {
  const box = document.createElement("div");
  box.className = "fight-open";
  data.modes.forEach((mode) => {
    const btn = document.createElement("button");
    btn.type = "button";
    // Выйти на ринг — главное дело этого экрана, и кнопка у него своя:
    // голубой с фиолетовым, та же пара, что на шкале опыта и на
    // выбранном приёме. Ровная заливка акцентом осталась там, где
    // кнопка служебная
    btn.className = "btn neon wide";
    btn.textContent = mode.emoji + " Вызвать на " + mode.title;
    btn.disabled = !data.can_fight;
    btn.addEventListener("click", () =>
      fightAction({ action: "open", mode: mode.code })
    );
    box.appendChild(btn);
  });
  return box;
}

function myChallenge(challenge) {
  const box = document.createElement("div");
  box.className = "fight-card";
  const head = document.createElement("p");
  head.className = "fight-line";
  head.textContent = challenge.mode.emoji + " Твой вызов на " + challenge.mode.title;
  box.appendChild(head);
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn secondary wide";
  btn.textContent = "Отозвать";  // отмена — не вход на ринг, цвет ей не нужен
  btn.addEventListener("click", () => fightAction({ action: "cancel" }));
  box.appendChild(btn);
  return box;
}

/** Кнопка ℹ️ рядом с именем соперника: открывает его карточку.
 *
 * Та же кнопка и то же место, куда она ведёт из списка игроков. Перед
 * боем надо знать, против кого выходишь, а не только как его звать:
 * уровень в строке не говорит ни об уроне, ни об уворот, ни о том,
 * чем соперник закрывается.
 *
 * Строка боя и строка вызова описывают бойца одинаково — `name`,
 * `emoji` и класс одной строкой, — а карточке нужен объект, как в
 * списке игроков. Переклад один на все места, где эта кнопка стоит.
 */
function rivalInfo(one) {
  return cardInfoButton({
    user_id: one.user_id,
    nickname: one.name,
    level: one.level,
    fclass: { emoji: one.emoji, title: one.fclass },
    pro: Boolean(one.pro),
    badge: one.badge || "",
  });
}

/** Сам значок ℹ️: кнопка у ника, открывающая карточку этого бойца.
 *
 * Один значок на весь город — в списке клуба, в строке вызова, в
 * списке дома, в семье и за решёткой. Прежде их было два, и
 * расходились они по мелочам: где-то подпись для диктора, где-то нет.
 */
function cardInfoButton(fighter) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "fighter-info";
  btn.textContent = "ℹ️";
  btn.title = "Карточка бойца";
  btn.setAttribute("aria-label", "Карточка бойца " + fighter.nickname);
  btn.addEventListener("click", () => showFighter(fighter));
  return btn;
}

function challengeList(data) {
  const box = document.createElement("div");
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Кто зовёт драться";
  box.appendChild(head);
  data.challenges.forEach((challenge) => {
    box.appendChild(fightCall(challenge, data));
  });
  return box;
}

/** Список тренировок: Тренер и свои бойцы одной полкой.
 *
 * Карточка в ней та же, что у живой заявки: это тот же выход на ринг,
 * и описывать его вторым способом значило бы делать из тренировки
 * другое дело, чем бой.
 */
function trainingList(data) {
  const box = document.createElement("div");
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "С кем поработать";
  box.appendChild(head);
  (data.training || []).forEach((challenge) => {
    box.appendChild(fightCall(challenge, data));
  });
  return box;
}

/** Карточка одного вызова: строка с соперником, подпись и кнопка.
 *
 * Режим в строке стоит, пока он один. У своего бойца их два — на
 * кулаки и на оружие, — и выбирают их кнопками: написать в строке
 * «кулачный бой» и поставить под ней кнопку с оружием значило бы
 * спорить с самим собой.
 */
function fightCall(challenge, data) {
  const card = document.createElement("div");
  card.className = "fight-card";
  const choices = (challenge.modes || []).length > 1 ? challenge.modes : null;
  const line = document.createElement("p");
  line.className = "fight-line";
  const said = document.createElement("span");
  said.textContent =
    (choices ? "" : challenge.mode.emoji + " ") + challenge.challenger.emoji +
    " " + challenge.challenger.name + " [" + challenge.challenger.level + "]";
  // Значок — сразу за уровнем, как в списке клуба и в доме: имя,
  // уровень, карточка. Режим боя идёт за ним: это про бой, а не про
  // того, кто зовёт, и между ником и его карточкой ему не место
  line.append(said, rivalInfo(challenge.challenger));
  const mode = document.createElement("span");
  mode.className = "fight-mode";
  mode.textContent = choices
    ? "— тренировка, выбирай чем"
    : "— " + challenge.mode.title
      + (challenge.personal ? ", лично тебе" : "");
  line.appendChild(mode);
  card.appendChild(line);
  // У заявки Тренера есть подпись: свободен — про отражение, занято —
  // почему сейчас нельзя. Без неё совпадение класса с твоим читалось
  // бы как ошибка, а исчезающая строка — как сбой
  if (challenge.npc && challenge.note) {
    const note = document.createElement("p");
    note.className = "fight-note";
    note.textContent = challenge.note;
    card.appendChild(note);
  }
  const locked = !data.can_fight || (challenge.npc && !challenge.open);
  if (choices) {
    // По кнопке на режим, обе в одну строку: это один и тот же выход
    // на ринг, и разводить их по разным местам значило бы делать из
    // них два разных дела
    const keys = document.createElement("div");
    keys.className = "fight-modes";
    choices.forEach((one) => {
      const key = document.createElement("button");
      key.type = "button";
      key.className = "btn neon";
      key.textContent = one.emoji + " " + one.title;
      key.disabled = locked;
      key.addEventListener("click", () =>
        fightAction({ action: "spar", npc: challenge.spar, mode: one.code })
      );
      keys.appendChild(key);
    });
    card.appendChild(keys);
    return card;
  }
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn neon wide";
  btn.textContent = "Принять вызов";
  btn.disabled = locked;
  btn.addEventListener("click", () =>
    fightAction(
      challenge.spar
        ? { action: "spar", npc: challenge.spar }
        : challenge.npc
          ? { action: "lesson" }
          : { action: "join", challenge_id: challenge.id }
    )
  );
  card.appendChild(btn);
  return card;
}

function fightBar(fighter) {
  const bar = document.createElement("div");
  bar.className = "fight-bar";
  const fill = document.createElement("span");
  fill.style.width = Math.max(0, Math.min(100, fighter.percent)) + "%";
  fill.className =
    fighter.percent < 20 ? "low" : fighter.percent < 80 ? "hurt" : "full";
  bar.appendChild(fill);
  return bar;
}

function fighterSide(fighter) {
  const box = document.createElement("div");
  box.className = "fight-side" + (fighter.you ? " you" : "");
  const name = document.createElement("p");
  name.className = "fight-name";
  const said = document.createElement("span");
  said.textContent = fighter.emoji + " " + fighter.name + " [" + fighter.level + "]";
  name.appendChild(said);
  // Карточка нужна про обоих: и про соперника, и про себя. Своя
  // лежит и на вкладке бойца, но уходить с табло посреди боя, чтобы
  // посмотреть, чем ты закрываешься, — не дело
  name.appendChild(rivalInfo(fighter));
  const hp = document.createElement("p");
  hp.className = "fight-hp";
  hp.textContent = fighter.hp + "/" + fighter.max_hp;
  const mark = document.createElement("p");
  mark.className = "fight-mark";
  mark.textContent = fighter.ready ? "✅ Готов" : "⏳ Думает";
  box.appendChild(name);
  box.appendChild(hp);
  box.appendChild(fightBar(fighter));
  box.appendChild(mark);
  return box;
}

// Что боец наметил, но ещё не отправил. Выбор живёт на странице до
// нажатия «Вперёд!»: передумать можно сколько угодно, судья узнает один раз.
// Ударов столько, сколько рук с оружием: со вторым оружием их два.
let turnDraft = { attacks: {}, block: null };

function draftReady(hands) {
  return Boolean(turnDraft.block) && hands.every((row) => turnDraft.attacks[row.hand]);
}

function turnPayload() {
  return { action: "turn", attacks: turnDraft.attacks, block: turnDraft.block };
}

function zoneList(column, repaint) {
  const box = document.createElement("div");
  box.className = "zone-list";
  column.rows.forEach((row) => {
    const label = document.createElement("label");
    label.className = "zone" + (column.chosen() === row.zone ? " on" : "");
    if (row.hint) label.title = row.hint;
    const dot = document.createElement("input");
    dot.type = "radio";
    dot.name = column.name;
    dot.value = row.zone;
    dot.checked = column.chosen() === row.zone;
    dot.addEventListener("change", () => {
      column.pick(row.zone);
      repaint();
    });
    const text = document.createElement("span");
    text.textContent = row.title;
    label.appendChild(dot);
    label.appendChild(text);
    box.appendChild(label);
  });
  return box;
}

function zoneColumns(hands, attacks, blocks, draft, prefix, repaint) {
  // Столбцы выбора хода: по столбцу на руку с оружием и один на защиту.
  const box = document.createElement("div");
  box.className = "zone-columns" + (hands.length > 1 ? " three" : "");

  // Заголовок короткий — «Удар 1», — а чем именно бьёт эта рука, говорит
  // подсказка: столбцов бывает три, и название оружия в них не помещается
  const columns = hands.map((hand, index) => ({
    title:
      hand.icon + " " +
      (hand.label || (hands.length > 1 ? "Удар " + (index + 1) : "Удар")),
    hint: hand.title,
    rows: attacks,
    name: prefix + "-attack-" + hand.hand,
    pick: (zone) => {
      draft().attacks[hand.hand] = zone;
    },
    chosen: () => draft().attacks[hand.hand],
  }));
  columns.push({
    title: "🛡 Блок",
    hint: "Что закрываем",
    rows: blocks,
    name: prefix + "-block",
    pick: (zone) => {
      draft().block = zone;
    },
    chosen: () => draft().block,
  });
  // Сначала все заголовки, потом все списки: они лежат двумя рядами одной
  // сетки, поэтому кнопки во всех столбцах начинаются на одной высоте —
  // даже когда длинное название оружия переносится на вторую строку.
  columns.forEach((column) => {
    const head = document.createElement("p");
    head.className = "zone-head";
    head.textContent = column.title;
    if (column.hint) head.title = column.hint;
    box.appendChild(head);
  });
  columns.forEach((column) => box.appendChild(zoneList(column, repaint)));
  return box;
}

// Советы подписчика — строкой над кнопками хода: слева про удар, справа
// про блок, по половине ширины на каждый. Раньше они стояли столбец в
// столбец с кнопками, и совет по удару растягивался на две руки — при
// трёх столбцах от этого разъезжалась вся сетка, а места совет занимал
// вдвое больше, чем нужно. Стоять ровно над своей кнопкой ему незачем:
// значок и так говорит, о чём он.
function tipsRow(scout) {
  const attack = scout && scout.attack_tip;
  const block = scout && scout.block_tip;
  if (!(attack && attack.move) && !(block && block.move)) return null;
  const box = document.createElement("div");
  box.className = "tips";
  box.appendChild(tipCell(attack));
  box.appendChild(tipCell(block));
  return box;
}

function tipCell(tip) {
  const box = document.createElement("div");
  box.className = "zone-tip";
  if (!tip || !tip.move) return box;  // советовать нечего — половина пустая
  const move = document.createElement("span");
  move.className = "zone-tip-move";
  move.textContent = "💡 " + tip.move;
  box.appendChild(move);
  if (tip.why) {
    const why = document.createElement("span");
    why.className = "zone-tip-why";
    why.textContent = tip.why;
    box.appendChild(why);
  }
  return box;
}

function paintDraft() {
  // Подсветка выбранного и кнопка отправки: пока не выбраны все удары и
  // блок, отправлять нечего
  document.querySelectorAll("#club-fights .zone").forEach((label) => {
    const dot = label.querySelector("input");
    label.classList.toggle("on", Boolean(dot && dot.checked));
  });
  const go = el("turn-go");
  const hands = (fightsData && fightsData.duel && fightsData.duel.hands) || [];
  if (go) go.disabled = !draftReady(hands);
}

// ---------- аналитик ----------
//
// Подсказки подписчика над кнопками хода. Строки две: одна помогает
// выбрать удар, другая — блок, и у каждой свой значок. Столбцы на
// телефоне узкие, предложение в них не помещается, поэтому панель стоит
// над ними целиком — но выше кнопок, как ей и положено.
//
// Разбор при этом свёрнут. Развёрнутый он занимает четыре строки и
// выталкивает с экрана шкалы здоровья — то самое, на что в бою смотрят
// непрерывно. Совет из разбора («бей в ноги») остаётся на виду всегда:
// он в клетках над кнопками, а не здесь.

// Развернул один раз — остаётся развёрнутым: экран рейда перерисовывается
// каждые две секунды, и без этого разбор захлопывался бы на глазах
let scoutOpen = false;

function scoutPanel(scout) {
  if (!scout || (!scout.attack && !scout.block)) return null;
  const box = document.createElement("details");
  box.className = "scout";
  box.open = scoutOpen;
  box.addEventListener("toggle", () => {
    scoutOpen = box.open;
  });

  const head = document.createElement("summary");
  head.className = "scout-head";
  head.textContent = "🔍 Аналитик" + (scout.title ? " · " + scout.title : "");
  box.appendChild(head);

  [["⚔️", scout.attack], ["🛡", scout.block]].forEach(([sign, text]) => {
    if (!text) return;
    const line = document.createElement("p");
    line.className = "scout-line";
    const mark = document.createElement("span");
    mark.className = "scout-mark";
    mark.textContent = sign;
    line.appendChild(mark);
    line.appendChild(document.createTextNode(text));
    box.appendChild(line);
  });
  return box;
}

// Приёмы бойца и его шкала — над кнопками хода. Приём жмут до выбора
// удара и блока, поэтому и стоит он выше: порядок на экране повторяет
// порядок в бою.
//
// Значок приёма цветной, когда энергии хватает, и серый, когда нет, — так
// и просили. Нажатый приём светится: заготовка ждёт своего момента и может
// провисеть несколько ходов, и боец должен видеть, что она в деле.
function abilityPanel(state, send) {
  if (!state || !state.tricks || !state.tricks.length) return null;
  // Куда слать нажатие: у ринга, отряда и рейда свои адреса, а панель одна
  send = send || ((trick) => useAbility("api/fight", trick, renderFights));
  const box = document.createElement("section");
  box.className = "tricks";

  // Сначала сами приёмы, шкала под ними. Приём выбирают по картинке, а
  // на шкалу смотрят уже потом — «хватит ли», — и подпись под шкалой
  // заодно перестала разрывать ряд и кнопки хода
  const row = document.createElement("div");
  row.className = "trick-row";
  state.tricks.forEach((trick) => {
    const card = document.createElement("button");
    card.type = "button";
    // Готов — цветной, не по карману или норма выбрана — серый, нажатый —
    // в зелёной обводке. Три состояния, и все видны с одного взгляда
    card.className =
      "trick" + (trick.ready ? "" : " cold") + (trick.armed ? " armed" : "");
    card.disabled = !trick.ready || trick.armed;
    card.title = trick.title + " · " + trick.cost + " ⚡\n" + trick.note;

    const pic = document.createElement("div");
    pic.className = "trick-pic";
    pic.appendChild(slotPicture(trick, trick.icon));

    // Цена лежит на самой картинке, на подложке. Подпись с названием
    // ушла: на телефоне она занимала столько же места, сколько картинка,
    // а прочесть её всё равно не выходило — приём узнают по рисунку.
    // Название осталось в подсказке по долгому нажатию
    const price = document.createElement("span");
    price.className = "trick-cost";
    price.textContent = trick.cost + " ⚡";
    pic.appendChild(price);
    card.appendChild(pic);

    card.addEventListener("click", () => send(trick));
    row.appendChild(card);
  });
  box.appendChild(row);

  const bar = document.createElement("div");
  bar.className = "energy";
  const fill = document.createElement("div");
  fill.className = "energy-fill";
  fill.style.width = Math.round((state.energy / state.max) * 100) + "%";
  bar.appendChild(fill);
  const label = document.createElement("span");
  label.className = "energy-label";
  label.textContent = "⚡ " + state.energy + " / " + state.max;
  bar.appendChild(label);
  box.appendChild(bar);

  const note = document.createElement("p");
  note.className = "energy-note";
  // Сколько даёт событие и сколько приёмов осталось на ход — два числа,
  // без которых шкала и лимит выглядят произволом
  const parts = [];
  if (state.source) parts.push(state.source);
  if (state.per_turn) {
    parts.push(
      state.left > 0
        ? "за ход осталось приёмов: " + state.left
        : "приёмы на этот ход кончились"
    );
  }
  note.textContent = parts.join(" · ");
  if (parts.length) box.appendChild(note);
  return box;
}

async function useAbility(where, trick, repaint) {
  if (busy) return;
  busy = true;
  try {
    const data = await post(where, { action: "ability", code: trick.code });
    repaint(data);
    haptic((feedback) => feedback.impactOccurred("medium"));
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

function turnForm(data) {
  const box = document.createElement("div");
  box.className = "turn-form";

  // Приёмы выше всего: их жмут до удара и блока
  const tricks = abilityPanel(data.duel.abilities);
  if (tricks) box.appendChild(tricks);

  // Разбор соперника — над кнопками: его видит только тот, кому он пришёл
  const scout = scoutPanel(data.duel.scout);
  if (scout) box.appendChild(scout);

  // Столбцов ударов столько, сколько рук с оружием, а блок бывает шире:
  // со щитом он держит три зоны вместо двух
  const hands = data.duel.hands || [{ hand: 0, icon: "👊", title: "Кулаки" }];
  const blocks = data.duel.blocks || data.blocks;

  const tips = tipsRow(data.duel.scout);
  if (tips) box.appendChild(tips);
  box.appendChild(
    zoneColumns(hands, data.attacks, blocks, () => turnDraft, "turn", paintDraft)
  );

  const go = document.createElement("button");
  go.type = "button";
  go.id = "turn-go";
  go.className = "btn neon wide";
  go.textContent = "Вперёд!";
  go.disabled = !draftReady(hands);
  go.addEventListener("click", () => {
    const move = turnPayload();
    turnDraft = { attacks: {}, block: null };
    fightAction(move);
  });
  box.appendChild(
    autoRow(go, data.duel, fightAction, "duel:" + data.duel.id + ":" + data.duel.number)
  );
  return box;
}

function duelPanel(data) {
  const duel = data.duel;
  const box = document.createElement("div");
  box.className = "fight-panel";

  const head = document.createElement("p");
  head.className = "fight-round";
  // Над сценой — только номер размена. Раунды и удары в них считает
  // ветка: там бой идёт сообщениями, и по ним надо понимать, где он.
  // На экране бой виден целиком, и три числа в шапке объясняли не бой,
  // а устройство счётчика
  head.textContent = duel.finished
    ? "🔔 Бой окончен"
    : duel.started
      ? "🔔 Ход " + duel.number
      : "🥊 Бойцы сошлись. Гонга ещё не было";
  box.appendChild(head);

  const board = document.createElement("div");
  board.className = "fight-board";
  duel.fighters.forEach((fighter, index) => {
    if (index) {
      const vs = document.createElement("span");
      vs.className = "fight-vs";
      vs.textContent = "VS.";
      board.appendChild(vs);
    }
    board.appendChild(fighterSide(fighter));
  });

  // Бой идёт сценой, если для его режима она нарисована. Табло
  // никуда не делось: оно же откат, если графика не приехала
  const code = duel.mode ? duel.mode.code : null;
  if (duel.started && SCENE_MODES.indexOf(code) >= 0) {
    box.appendChild(ringSceneBox(data, board));
  } else {
    sceneStop(ringScene);
    box.appendChild(board);
  }

  if (duel.finished) {
    box.appendChild(finishCard(duel));
  } else if (!duel.started) {
    box.appendChild(standoff(duel));
  } else if (duel.yours && !duel.resting && !duel.chosen.attack) {
    box.appendChild(turnForm(data));
  } else if (duel.yours && duel.chosen.attack) {
    const wait = document.createElement("p");
    wait.className = "fight-line";
    wait.textContent = "Выбор принят. Ждём соперника.";
    box.appendChild(wait);
    // Выключатель остаётся на виду и после удара: автобой нажимает
    // быстро, и если кнопку убирать на время ожидания, выключить его
    // будет негде — он снова ударит раньше, чем она вернётся
    box.appendChild(autoRow(null, duel, fightAction));
  } else if (duel.resting) {
    const rest = document.createElement("p");
    rest.className = "fight-line";
    rest.textContent = "Судья развёл по углам. Следующий раунд вот-вот.";
    box.appendChild(rest);
  }

  if (duel.log.length) box.appendChild(fightLog(duel));
  return box;
}

// ---------- сцена боя ----------
//
// Сцена одна, а экранов с ней два: ринг и групповой бой. На ринге
// показывают свою дуэль; в групповом бою — свою пару, и только её.
// В зале дерутся шестеро, а смотреть человек может лишь туда, где
// дерётся он сам: чужие размены остаются словами в журнале.
//
// Общее у двух экранов всё, кроме того, откуда берётся ход и кто
// выходит друг против друга: холст, атласы, очередь ходов, кадры,
// прелоадер и откат на табло. Поэтому машинка одна, а мест для показа
// два. Каждое место помнит свой показ и своё «опрос ждёт конца
// анимации»: бой на ринге и бой в зале идут независимо.
//
// Показ живёт вне панели: панель пересобирается на каждом опросе, а
// сцена не должна из-за этого начинаться заново.

var ringScene = { show: null, awaits: false, paint: paintRing };
var partyScene = {
  show: null,
  awaits: false,
  paint: paintParty,
  // Какой бой смотрим и какой его размен уже показан: по этому видно,
  // что в журнале свежее, а что было до того, как человек открыл экран
  battle: null,
  seen: 0,
};

function paintRing() {
  if (fightsData) renderFights(fightsData);
}

function paintParty() {
  if (battleData) renderBattle(battleData);
}

// Режимы, у которых сцена нарисована. Кулачный идёт своими образами,
// оружейный — снаряжением: какую папку брать, решает сервер
// (`art_line_of`), и с оружием, которое ещё не рисовали, боец выходит
// кулачной фигурой. Незнакомый режим остаётся на табло: показывать его
// чужими кадрами значило бы врать про бой
const SCENE_MODES = ["fist", "armed"];

/** Идёт ли сейчас сцена, которой есть что доиграть.
 *
 * Опрос приходит каждые пару секунд и приносит БУДУЩЕЕ: здоровье,
 * энергию и итог боя после удара, который на экране ещё не случился.
 * Выложить это сразу значит рассказать конец раньше самого боя — а
 * бой для того и рисуют, чтобы на него смотреть.
 */
function scenePlaying(screen) {
  const show = screen.show;
  return Boolean(
    show && show.stage && show.box && show.box.isConnected &&
      (!show.stage.done() || show.queue.pending())
  );
}

/** То же, но не спрашивая, висит ли полотно на странице.
 *
 * Нужно там, где решают, кого ставить напротив: показ, только что
 * открытый и ещё не попавший в панель, — это тоже идущий бой, и
 * менять ему пару нельзя.
 *
 * Ход, который ждёт своих полос, лежит в очереди, и раскадровке в
 * этот миг доигрывать нечего. Не считай его — и панель выложит итог
 * поверх размена, который ещё не начался.
 */
function sceneBusy(screen) {
  const show = screen.show;
  return Boolean(
    show && (!show.stage || !show.stage.done() || show.queue.pending())
  );
}

function sceneStop(screen) {
  const show = screen.show;
  if (!show) return;
  if (show.frame) cancelAnimationFrame(show.frame);
  screen.show = null;
}

function sceneTick(screen, now) {
  const show = screen.show;
  if (!show) return;
  // Панель могли закрыть или сменить вкладку. Рисовать в отцепленное
  // полотно некому, а кадры при этом считаются каждые 16 миллисекунд
  if (show.box && !show.box.isConnected && show.shown) {
    sceneStop(screen);
    return;
  }
  // Полотно ещё не в панели: показ открыли до перерисовки, чтобы сцена
  // началась с тех полос, которые человек видел. Кадры считаем, а
  // умирать не спешим — панель приедет следующей строкой
  if (show.box && show.box.isConnected) show.shown = true;
  // Первый кадр задаёт отсчёт: иначе сцена стартовала бы с большого
  // времени и всё расписание оказалось бы в прошлом
  if (show.started === null) show.started = now;
  show.stage.at(now - show.started + show.skip);
  // Ход мог ждать своих полос. Спрашиваем каждый кадр: это дешевле
  // таймера, и играться он начнёт с текущего мига, а не из прошлого
  if (show.queue.pending()) sceneDeal(screen);
  try {
    drawStage(show.ctx, show.stage, show.assets, show.scene);
  } catch (error) {
    // Падать на кадре нельзя: лучше вернуть табло, чем замерший canvas
    sceneFail(screen, show, error);
    return;
  }
  // Доиграли всё, что было расставлено, а опрос ждал — выкладываем:
  // итог боя, энергия и кнопки следующего хода появляются ровно
  // тогда, когда их уже видно на сцене
  if (screen.awaits && show.stage.done()) {
    screen.awaits = false;
    screen.paint();
  }
  show.frame = requestAnimationFrame((at) => sceneTick(screen, at));
}

function sceneFail(screen, show, error) {
  console.warn("сцена боя не поднялась, возвращаем табло", error);
  // Отказ сцены — тоже падение, просто пойманное. Со стороны игрока он
  // выглядит как «бой не загрузился», а в журнале при этом чисто: все
  // запросы двухсотые, картинки едут из бакета мимо сервера. Поэтому
  // причину относим на сервер сами — в сообщении стоит адрес того, что
  // не приехало, и по нему видно, какой полосы не хватило
  reportOops(error, "сцена боя");
  if (show.box && show.fallback && show.box.parentNode) {
    show.box.parentNode.replaceChild(show.fallback, show.box);
  }
  sceneStop(screen);
  // Сцены больше нет — ждать нечего: отложенный ответ выкладываем
  // сразу, иначе бой замрёт на последнем, что успели нарисовать
  if (screen.awaits) {
    screen.awaits = false;
    screen.paint();
  }
}

// Прелоадер: пока едет графика участников, человек видит прогресс, а
// не пустую сцену. Открываем по готовности критического пути
function sceneOpen(screen, show) {
  const veil = show.veil;
  const bar = show.bar;
  let alive = true;
  const watch = setInterval(() => {
    if (!alive) return;
    bar.style.width = Math.round(show.assets.progress() * 100) + "%";
  }, 80);

  return show.assets
    .prepare()
    .then(() => {
      clearInterval(watch);
      alive = false;
      bar.style.width = "100%";
      veil.classList.add("gone");
      // Увороты догружаются при уже открытой сцене: первый уворот
      // случается не на первом ходу
      show.assets.finish().catch((error) => {
        console.warn("увороты догрузить не удалось", error);
      });
      show.frame = requestAnimationFrame((at) => sceneTick(screen, at));
    })
    .catch((error) => {
      clearInterval(watch);
      alive = false;
      sceneFail(screen, show, error);
    });
}

// Новые ходы из опроса — в очередь, очередь — в раскадровку
function sceneFeed(screen, turns, sides, past) {
  const show = screen.show;
  if (!show) return;
  for (let i = 0; i < turns.length; i += 1) {
    show.queue.push(turns[i]);
  }
  // Последнее, что опрос сказал про здоровье. Помним отдельно: ход
  // может подождать своих полос, а сверяться с опросом до него нельзя
  show.sides = sides;
  sceneDeal(screen, past);
}

/** Разобрать очередь: ходы — в раскадровку, здоровье — из опроса.
 *
 * `past` — это уже случившееся до открытия сцены. Такое досматривается
 * мгновенно, и графика ему не нужна вовсе: ни один его кадр на экран
 * не попадёт.
 */
function sceneDeal(screen, past) {
  const show = screen.show;
  if (!show) return;
  // Раскадровки может ещё не быть: манифесты едут, а опрос уже принёс
  // следующий ход. В очередь он уже лёг, а разбирать очередь некому —
  // разберём, когда раскадровка появится. Опустошить её сейчас значило
  // бы потерять этот ход: второй раз очередь его не примет
  if (!show.stage) return;

  // Полосы размена ещё в пути. Проиграть ход сейчас — это показать
  // замах стойкой: бойцы сходятся, а удара нет. Так и выглядел первый
  // размен вооружённого боя, пока ход не ждал своих полос. Ход лежит в
  // очереди, а кадры сцены спрашивают каждый кадр
  if (!past && show.queue.pending() && !show.assets.roundReady()) return;

  // Сперва подкладываем ход, и только потом сверяемся с опросом.
  // Порядок решает всё: опрос приносит здоровье ПОСЛЕ всего хода, с
  // обоими ударами. Пока он шёл первым, раскадровке в этот миг было
  // нечего доигрывать, она число принимала — и урон от ответного
  // удара выскакивал до того, как тот начался, а потом показывался
  // второй раз, уже своей анимацией. Накормленная ходом раскадровка
  // знает, что ей есть что играть, и будущее отвергает сама
  const fresh = show.queue.drain();
  if (fresh.length) {
    show.stage.feed(fresh);
  }

  // Здоровье из опроса. Лечение случается между разменами, в момент
  // нажатия, и ударом не объясняется: без этой сверки полоса остаётся
  // той, какой её оставил последний удар. Раскадровка принимает число
  // только когда ей нечего доигрывать
  (show.sides || []).forEach((fighter, index) => {
    show.stage.sync(index ? "right" : "left", fighter.hp);
  });
}

/** Открыть показ: холст, прелоадер, атласы и раскадровка.
 *
 * `plan` — что показывать: `key` (чей это бой; сменился ключ — сцена
 * начинается заново), `sides` (двое, свой слева), `cast` (с какими
 * полосами они выходят), `turns` (весь журнал этой пары), `fresh`
 * (те его ходы, которые надо показать живьём), `fallback` (что
 * вернуть на место сцены, если графика не приехала).
 */
function sceneHold(screen, plan) {
  const box = document.createElement("div");
  box.className = "fight-scene";

  const canvas = document.createElement("canvas");
  canvas.className = "fight-canvas";
  box.appendChild(canvas);

  const veil = document.createElement("div");
  veil.className = "fight-veil";
  const word = document.createElement("p");
  word.className = "fight-veil-word";
  word.textContent = "Бойцы выходят…";
  veil.appendChild(word);
  const track = document.createElement("div");
  track.className = "fight-veil-track";
  const bar = document.createElement("div");
  bar.className = "fight-veil-bar";
  track.appendChild(bar);
  veil.appendChild(track);
  box.appendChild(veil);

  const cast = plan.cast || plan.sides;
  const lines = [];
  for (let i = 0; i < cast.length; i += 1) {
    if (lines.indexOf(cast[i].art_line) < 0) lines.push(cast[i].art_line);
  }

  const assets = fightAssets({ base: document.body.dataset.combat || "" });
  // Человек попросил систему не анимировать — уважаем: позы остаются,
  // плавность и покачивание уходят
  const calm = window.matchMedia
    ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
    : false;

  sceneStop(screen);
  const show = {
    key: plan.key,
    foe: plan.foe === undefined ? null : plan.foe,
    box: box,
    shown: false,
    fallback: plan.fallback,
    canvas: canvas,
    ctx: null,
    veil: veil,
    bar: bar,
    assets: assets,
    scene: null,
    queue: fightQueue().reset(plan.key),
    // Чьё здоровье сверять с опросом. Обновляется каждым опросом, а
    // держится здесь: ход может ждать полос, и сверка ждёт вместе с ним
    sides: plan.sides,
    stage: null,
    started: null,
    skip: null,
    frame: null,
  };
  screen.show = show;

  assets
    .open(lines)
    .then((scene) => {
      if (screen.show !== show) return null;
      show.scene = scene;
      const ratio = Math.min(
        window.devicePixelRatio || 1,
        scene.rendering.maximumDevicePixelRatio,
      );
      canvas.width = scene.logicalSize.width * ratio;
      canvas.height = scene.logicalSize.height * ratio;
      canvas.style.aspectRatio =
        scene.logicalSize.width + " / " + scene.logicalSize.height;
      show.ctx = canvas.getContext("2d");
      // Рисуем в логических единицах сцены: все числа в манифестах и
      // фоне заданы в них, и пересчитывать их в пиксели устройства
      // в каждом кадре значило бы развести два набора координат
      show.ctx.scale(ratio, ratio);
      show.stage = fightStage({
        timing: sceneTimings(assets, lines[0]),
        calm: calm,
      });
      show.stage.cast(sceneCast(cast[0], "left"), sceneCast(cast[1], "right"));
      // Сколько уже случилось до открытия сцены. Панель могли открыть
      // на десятом ходу: проигрывать весь бой заново нечестно, это
      // живая сцена, а не запись, — такое досматриваем мгновенно.
      //
      // Считаем ровно здесь, а не при первом ходе с событиями. Гонг
      // звенит, когда журнал ещё пуст: сцена открывается с нулём, и
      // первый размен приходит уже ПОСЛЕ неё — он живой и его надо
      // показать. Пока это решалось при первом же ходе, он и уезжал в
      // «уже случившееся», то есть первый удар боя не показывался
      // никогда
      const old = (plan.turns || []).filter(
        (turn) => (plan.fresh || []).indexOf(turn) < 0
      );
      // Уже случившееся — мимо ожидания полос: его кадры не покажутся
      // ни разу, и держать из-за них сцену незачем. А вот отсчёт
      // «досмотренного» надо снять именно сейчас, до живых ходов
      sceneFeed(screen, old, plan.sides, true);
      show.skip = show.stage.length();
      // А это — живое: в групповом бою пару меняют каждый раунд, и
      // размен с новым соперником приходит вместе с ней. Сцена для
      // него открывается только теперь, но показать его надо целиком,
      // а не досчитать мгновенно вместе с прошлым
      if (plan.fresh && plan.fresh.length) {
        sceneFeed(screen, plan.fresh, plan.sides);
      }
      return sceneOpen(screen, show);
    })
    .catch((error) => {
      if (screen.show === show) sceneFail(screen, show, error);
    });

  return box;
}

// Тайминги берём у манифеста того, кто слева: наборы нарезаны одной
// длительностью, и держать два расписания незачем
function sceneTimings(assets, line) {
  const names = [
    "approach", "attack", "contact", "hitReaction", "breakHold",
    "dodge", "retreat", "counterRetreat", "ko", "swayPeriod",
  ];
  const out = {};
  for (let i = 0; i < names.length; i += 1) {
    out[names[i]] = assets.timing(line, names[i]);
  }
  return out;
}

function sceneCast(fighter, side) {
  return {
    id: fighter.user_id,
    name: fighter.name,
    line: fighter.art_line,
    hp: fighter.hp,
    maxHp: fighter.max_hp,
    side: side,
  };
}

// ---------- сцена ринга ----------

// Свой боец всегда слева — так просил владелец. Зрителю слева тот, кто
// вызвал: иначе одна и та же пара выглядела бы по-разному у разных
// зрителей
function fightSides(duel) {
  const sides = (duel.fighters || []).slice(0, 2);
  if (sides.length === 2 && sides[1].you) {
    return [sides[1], sides[0]];
  }
  return sides;
}

function ringSceneBox(data, fallback) {
  const duel = data.duel;
  const sides = fightSides(duel);
  for (let i = 0; i < sides.length; i += 1) {
    // Без имени папки образов грузить нечего. Это не повод падать:
    // старое табло на месте
    if (!sides[i].art_line) return fallback;
  }

  // Опрос приходит каждые пару секунд, и панель собирается заново. Если
  // сцена уже идёт и это тот же бой — отдаём её как есть, только
  // подкладываем новые ходы. Иначе бой начинался бы с первого удара
  // каждые две секунды
  const show = ringScene.show;
  if (show && show.key === duel.id) {
    show.fallback = fallback;
    sceneFeed(ringScene, duel.log || [], sides);
    return show.box;
  }
  return sceneHold(ringScene, {
    key: duel.id,
    sides: sides,
    turns: duel.log || [],
    fresh: [],
    fallback: fallback,
  });
}

// ---------- сцена своей пары в групповом бою ----------
//
// Пару в зале меняют каждый раунд, и это главное отличие от ринга:
// сцена живёт не весь бой, а ровно столько, сколько стоит эта пара.
// Пришёл размен с новым соперником — сцена начинается заново, с ним.

// Размены этого игрока: ход пары записывает здоровье обоих её бойцов,
// и по своему номеру в нём размен и узнаётся. Чужие пары так же точно
// остаются за кадром
function partyRounds(battle, meId) {
  const me = String(meId);
  return (battle.log || []).filter(
    (turn) => turn && turn.hp_after && turn.hp_after[me] !== undefined
  );
}

// Кто стоял напротив в этом размене
function partyFoeOf(turn, meId) {
  const me = String(meId);
  const ids = Object.keys(turn.hp_after || {}).filter((one) => one !== me);
  return ids.length ? Number(ids[0]) : null;
}

function partyMe(battle) {
  return (battle.party || []).find((one) => one.you) || null;
}

/** Что из журнала этот экран ещё не показывал.
 *
 * Открыли панель на десятом раунде — девять предыдущих не отыгрываем:
 * это живая сцена, а не запись. Поэтому при первом взгляде на бой весь
 * его журнал записывается в «уже было».
 */
function partyFresh(battle) {
  const me = partyMe(battle);
  if (!me) return [];
  const mine = partyRounds(battle, me.user_id);
  if (partyScene.battle !== battle.id) {
    partyScene.battle = battle.id;
    partyScene.seen = mine.length ? mine[mine.length - 1].number : 0;
  }
  return mine.filter((turn) => turn.number > partyScene.seen);
}

function partyCast(member, hp) {
  const at = hp ? hp[String(member.user_id)] : undefined;
  return {
    user_id: member.user_id,
    name: member.name,
    art_line: member.art_line,
    hp: at === undefined || at === null ? member.hp : at,
    max_hp: member.max_hp,
  };
}

// Двое на сцене: свой слева, как и на ринге. `hp` — полосы, с которыми
// они выходят; пусто — те, что в составе сейчас
function partySides(battle, me, foeId, hp) {
  const foe = (battle.party || []).find((one) => one.user_id === foeId);
  if (!foe || !foe.art_line || !me.art_line) return null;
  return [partyCast(me, hp), partyCast(foe, hp)];
}

/** Открыть или накормить показ своей пары.
 *
 * Зовётся ДО перерисовки панели: размен приходит вместе с новой парой
 * и новым здоровьем, и сцена обязана начаться с тех полос, какие были
 * до удара. Панель в этот миг ещё показывает прошлое — она и останется
 * прошлой, пока сцене есть что доигрывать.
 */
function partyScenePlay(battle) {
  const me = partyMe(battle);
  const code = battle.mode ? battle.mode.code : null;
  if (!me || !me.art_line || SCENE_MODES.indexOf(code) < 0) {
    sceneStop(partyScene);
    return;
  }
  const mine = partyRounds(battle, me.user_id);
  const fresh = partyFresh(battle);
  const show = partyScene.show;
  // Кого ставим напротив: того, с кем только что был размен, — а если
  // показывать нечего, того, с кем свела пара этого раунда. Пока сцена
  // доигрывает, пару не меняем: следующий раунд уже свёл игрока с
  // другим, а на экране ещё идёт бой, который он провёл
  const foe = fresh.length
    ? partyFoeOf(fresh[0], me.user_id)
    : sceneBusy(partyScene)
      ? show.foe
      : me.rival_id;
  if (foe === null || foe === undefined) {
    sceneStop(partyScene);
    return;
  }
  const his = mine.filter((turn) => partyFoeOf(turn, me.user_id) === foe);
  const live = fresh.filter((turn) => partyFoeOf(turn, me.user_id) === foe);
  const sides = partySides(battle, me, foe, null);
  if (!sides) {
    sceneStop(partyScene);
    return;
  }
  const key = battle.id + ":" + foe;
  if (show && show.key === key) {
    sceneFeed(partyScene, his, sides);
  } else {
    sceneHold(partyScene, {
      key: key,
      foe: foe,
      sides: sides,
      // Полосы на открытии — те, что были ДО показываемого размена:
      // иначе урон окажется на экране раньше удара, которым его нанесли
      cast: partySides(battle, me, foe, live.length ? live[0].hp_before : null),
      turns: his,
      fresh: live,
      fallback: document.createElement("div"),
    });
  }
  his.forEach((turn) => {
    if (turn.number > partyScene.seen) partyScene.seen = turn.number;
  });
}

// Полотно своей пары — в панель. Собирает его `partyScenePlay`: к
// перерисовке сцена уже открыта и накормлена
function partySceneBox() {
  return partyScene.show ? partyScene.show.box : null;
}

// ---------- сцена рейда ----------
//
// Третье место для той же машинки. Устроено оно как зал: смотрящий
// видит только свой размен, чужие остаются словами в журнале, — но
// напротив стоит не игрок, а босс казино или солдат охраны. Их линии
// едут с сервера тем же полем `art_line`, и сцена об этом ничего не
// знает: для неё это очередная папка образов.
//
// Противника меняют не каждую волну, а когда добьют: пока гопник
// стоит, боец весь рейд работает его одного. Поэтому ключ показа —
// рейд и номер противника, и живёт сцена ровно столько, сколько стоит
// этот противник.

var raidScene = {
  show: null,
  awaits: false,
  paint: paintRaid,
  // Какой рейд смотрим и какой его размен уже показан
  raid: null,
  seen: 0,
};

function paintRaid() {
  if (raidData) renderRaid(raidData);
}

// Размены этого бойца: ход записывает здоровье обоих, и по своему
// номеру в нём размен и узнаётся
function raidRounds(raid, meId) {
  const me = String(meId);
  return (raid.log || []).filter(
    (turn) => turn && turn.hp_after && turn.hp_after[me] !== undefined
  );
}

// Кто стоял напротив в этом размене. У противника рейда номер
// отрицательный: он не игрок, и с чужим user_id не путается
function raidFoeOf(turn, meId) {
  const me = String(meId);
  const ids = Object.keys(turn.hp_after || {}).filter((one) => one !== me);
  return ids.length ? Number(ids[0]) : null;
}

function raidMe(raid) {
  return (raid.party || []).find((one) => one.you) || null;
}

/** Что из журнала этот экран ещё не показывал.
 *
 * Вошли в рейд на пятой волне — предыдущие не отыгрываем: это живая
 * сцена, а не запись. Поэтому при первом взгляде весь журнал
 * записывается в «уже было».
 */
function raidFresh(raid) {
  const me = raidMe(raid);
  if (!me) return [];
  const mine = raidRounds(raid, me.user_id);
  if (raidScene.raid !== raid.id) {
    raidScene.raid = raid.id;
    raidScene.seen = mine.length ? mine[mine.length - 1].number : 0;
  }
  return mine.filter((turn) => turn.number > raidScene.seen);
}

function raidCast(one, id, hp) {
  const at = hp ? hp[String(id)] : undefined;
  return {
    user_id: id,
    name: one.name || one.title,
    art_line: one.art_line,
    hp: at === undefined || at === null ? one.hp : at,
    max_hp: one.max_hp,
  };
}

// Двое на сцене: свой слева, противник справа — как на ринге
function raidSides(raid, me, number, hp) {
  const foe = (raid.gang || []).find((one) => one.number === number);
  if (!foe || !foe.art_line || !me.art_line) return null;
  return [raidCast(me, me.user_id, hp), raidCast(foe, foe.number, hp)];
}

/** Открыть или накормить показ своего размена в рейде.
 *
 * Зовётся ДО перерисовки панели: размен приходит вместе с новым
 * здоровьем, и сцена обязана начаться с тех полос, какие были до
 * удара.
 */
function raidScenePlay(raid) {
  const me = raidMe(raid);
  if (!me || !me.art_line) {
    sceneStop(raidScene);
    return;
  }
  const mine = raidRounds(raid, me.user_id);
  const fresh = raidFresh(raid);
  const show = raidScene.show;
  // Кого ставим напротив: того, с кем только что был размен, — а если
  // показывать нечего, того, на кого боец нацелен сейчас. Пока сцена
  // доигрывает, противника не меняем: добитого уже сменил следующий,
  // а на экране ещё идёт бой с прежним
  const foe = fresh.length
    ? raidFoeOf(fresh[0], me.user_id)
    : sceneBusy(raidScene)
      ? show.foe
      : raid.foe
        ? raid.foe.number
        : raid.boss
          ? raid.boss.number
          : null;
  if (foe === null || foe === undefined) {
    sceneStop(raidScene);
    return;
  }
  const his = mine.filter((turn) => raidFoeOf(turn, me.user_id) === foe);
  const live = fresh.filter((turn) => raidFoeOf(turn, me.user_id) === foe);
  const sides = raidSides(raid, me, foe, null);
  if (!sides) {
    sceneStop(raidScene);
    return;
  }
  const key = raid.id + ":" + foe;
  if (show && show.key === key) {
    sceneFeed(raidScene, his, sides);
  } else {
    sceneHold(raidScene, {
      key: key,
      foe: foe,
      sides: sides,
      // Полосы на открытии — те, что были ДО показываемого размена:
      // иначе урон окажется на экране раньше удара
      cast: raidSides(raid, me, foe, live.length ? live[0].hp_before : null),
      turns: his,
      fresh: live,
      fallback: document.createElement("div"),
    });
  }
  his.forEach((turn) => {
    if (turn.number > raidScene.seen) raidScene.seen = turn.number;
  });
}

// Полотно рейда — в панель. Собирает его `raidScenePlay`: к
// перерисовке сцена уже открыта и накормлена
function raidSceneBox() {
  return raidScene.show ? raidScene.show.box : null;
}

function standoff(duel) {
  // Гонг даёт тот, кто звал: соперник вышел, и его надо разглядеть до
  // первого удара. Второй в это время ждёт и может уйти.
  const box = document.createElement("div");
  box.className = "fight-standoff";
  const line = document.createElement("p");
  line.className = "fight-line";
  line.textContent = duel.yours_to_start
    ? "Соперник вышел. Начинать?"
    : "Ждём, пока вызвавший даст гонг.";
  box.appendChild(line);
  if (duel.yours_to_start) {
    const go = document.createElement("button");
    go.type = "button";
    go.className = "btn neon wide";
    go.textContent = "🥊 Выйти на ринг";
    go.addEventListener("click", () => fightAction({ action: "go" }));
    box.appendChild(go);
  }
  if (duel.yours) {
    const back = document.createElement("button");
    back.type = "button";
    back.className = "btn secondary wide";
    back.textContent = "Отказаться";
    back.addEventListener("click", () => fightAction({ action: "back" }));
    box.appendChild(back);
  }
  return box;
}

function finishCard(duel) {
  // Итог теми же словами, что судья сказал в ветке
  const box = document.createElement("div");
  box.className = "fight-finish";
  (duel.summary || []).forEach((said) => {
    if (!said) return;
    const line = document.createElement("p");
    line.className = "log-line";
    line.textContent = said;
    box.appendChild(line);
  });
  const close = document.createElement("button");
  close.type = "button";
  close.className = "btn neon wide";
  close.textContent = "Завершить бой";
  close.addEventListener("click", () => fightAction({ action: "done" }));
  box.appendChild(close);
  return box;
}

// Слова судьи об одном ударе. Урон в них подсвечен: обычный синим,
// критический и пробитый блок — красным. Порядок строк и ударов один и тот
// же, поэтому по номеру строки видно, каким был размен.
const DAMAGE = /−\d+/;

function judgeLine(text, strike) {
  const line = document.createElement("p");
  line.className = "log-line";
  const hit = DAMAGE.exec(text);
  if (!hit) {
    line.textContent = text;
    return line;
  }
  const heavy = strike && (strike.outcome === "crit" || strike.outcome === "break");
  const amount = document.createElement("span");
  amount.className = heavy ? "dmg crit" : "dmg";
  amount.textContent = hit[0];
  line.appendChild(document.createTextNode(text.slice(0, hit.index)));
  line.appendChild(amount);
  line.appendChild(document.createTextNode(text.slice(hit.index + hit[0].length)));
  return line;
}

function judgeLines(turn, into, newestFirst) {
  const lines = (turn.lines || []).map((said, index) => [
    said,
    (turn.strikes || [])[index],
  ]);
  if (newestFirst) lines.reverse();
  lines.forEach(([said, strike]) => into.appendChild(judgeLine(said, strike)));
  return into;
}

function fightLog(duel) {
  // Слова судьи сплошным текстом, по порядку боя: сверху первый удар,
  // внизу последний, под ним — конец боя. Порядок один на всю длину —
  // и между разменами, и внутри размена. Прежде размены шли от нового
  // к старому, а строки внутри одного в прямом порядке, и лента
  // читалась то вниз, то вверх.
  //
  // Лента стоит под сценой, и читают её, досмотрев бой: сверху вниз,
  // как он и шёл. Свежее сверху нужно там, где за лентой следят на
  // ходу, — в рейде на десять бойцов; здесь бойца двое, и лента
  // короткая.
  //
  // Раундов не считаем: в ветке их держит заголовок сообщения.
  const box = document.createElement("div");
  box.className = "fight-log";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Ход боя";
  box.appendChild(head);
  duel.log.forEach((turn) => judgeLines(turn, box));
  return box;
}

// ---------- рейд ----------
//
// Отряд против одного босса. Волна — это по разу на каждого: нажал «Вперёд!» —
// размен посчитан сразу, не нажал за полминуты — пропустил удар. Экран
// опрашивает сервер, потому что волна может кончиться и без тебя.

let raidData = null;
let raidTimer = null;
let raidRate = 0;
let raidWasOver = false;
// Развёрнута ли карточка босса под заголовком
let bossOpen = false;
let raidBusy = false;
let raidClock = null;
// Что нарисовано на экране: по этой метке видно, изменилось ли хоть что-то
let raidPainted = null;
let raidDraft = { attacks: {}, block: null };
let raidWave = null;

// Как часто спрашивать состояние рейда. Пока идёт бой или собирается
// отряд — каждые две секунды: там волна идёт на секундах, и опоздать
// нельзя. Когда ничего не идёт, спрашивать так же часто незачем: экран
// всё равно показывает одно и то же, а каждый опрос — это девять
// запросов в базу и двадцать шесть килобайт по мобильной сети. На
// пустом экране это тридцать опросов в минуту ни для чего.
const RAID_POLL_LIVE = 2000;
const RAID_POLL_IDLE = 10000;

function raidPollRate(data) {
  return data && (data.raid || data.lobby || (data.lobbies || []).length)
    ? RAID_POLL_LIVE
    : RAID_POLL_IDLE;
}

function startWatchingRaid() {
  if (raidTimer) return;
  loadRaid();
  armRaidPoll(RAID_POLL_LIVE);
  // Часы тикают чаще, чем ходит опрос: секунда на экране должна быть секундой
  if (!raidClock) raidClock = setInterval(paintClocks, 250);
}

function armRaidPoll(rate) {
  if (raidTimer && raidRate === rate) return;
  if (raidTimer) clearInterval(raidTimer);
  raidRate = rate;
  raidTimer = setInterval(loadRaid, rate);
}

function stopWatchingRaid() {
  if (!raidTimer) return;
  clearInterval(raidTimer);
  raidTimer = null;
  autoForget();
  raidRate = 0;
  if (raidClock) clearInterval(raidClock);
  raidClock = null;
}

/** Срок в часах, минутах и секундах: 01:59:03.

    Длинные сроки — смена, занятие, тренировка, отсидка — читают именно
    так: «осталось 119:03» про два часа не говорит ничего, а «01:59:03»
    говорит всё. Рядом живёт `longClock` — тот же срок словами, для
    мест, где секунды не нужны вовсе. */
function fullClock(seconds) {
  const left = Math.max(0, Math.round(seconds));
  const hours = Math.floor(left / 3600);
  const minutes = Math.floor((left % 3600) / 60);
  const rest = left % 60;
  return [hours, minutes, rest]
    .map((one) => String(one).padStart(2, "0"))
    .join(":");
}

function clockText(seconds) {
  if (seconds <= 0) return "время вышло";
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return minutes
    ? minutes + ":" + String(rest).padStart(2, "0")
    : rest + " сек";
}

function paintClocks() {
  // Срок сбора приезжает с сервера один раз на опрос, а рисуем мы его каждую
  // секунду: до чего осталось, считаем по часам телефона от того ответа.
  //
  // Часы одни на все сборы — и в подвал, и в групповой бой: считают они
  // одно и то же, а разнятся одним словом, и слово лежит в самой строке
  document.querySelectorAll(".lobby-clock").forEach((node) => {
    const until = Number(node.dataset.until || 0);
    const left = leftBy(until);
    node.textContent = (node.dataset.word || "⏳ Через ") + clockText(left);
    // Полоса под часами, если она есть: тот же остаток, но видно его
    // не читая — сколько прошло и сколько ещё стоять
    const bar = node.parentNode
      && node.parentNode.querySelector(".lobby-fill");
    if (bar) bar.style.width = barWidth(left, Number(node.dataset.whole || 0));
  });
}

function lobbyClock(lobby, word) {
  const line = document.createElement("p");
  line.className = "fight-row-note lobby-clock";
  const said = word || "⏳ Выходим через ";
  line.dataset.until = String(Date.now() + (lobby.seconds_left || 0) * 1000);
  line.dataset.word = said;
  line.textContent = said + clockText(lobby.seconds_left || 0);
  return line;
}

async function loadRaid() {
  try {
    const response = await fetch("api/raid", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (response.status === 404) {
      el("raid-note").textContent = "Сначала заведи бойца в личке бота.";
      return;
    }
    if (!response.ok) throw new Error("Подвал не отвечает.");
    renderRaid(await response.json());
  } catch (error) {
    el("raid-note").textContent = error.message;
  }
}

async function raidAction(payload) {
  if (raidBusy) return;
  raidBusy = true;
  // Всё, что между поднятым флагом и `finally`, обязано лежать внутри `try`:
  // иначе любой бросок оставляет флаг поднятым, и кнопки замолкают навсегда
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/raid", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const body = await response.json();
    if (!response.ok) {
      popup("Рейд", body.error || "Не вышло.");
      return;
    }
    renderRaid(body);
  } catch (error) {
    popup("Рейд", error.message);
  } finally {
    raidBusy = false;
  }
}

function raidShape(data) {
  // Из чего собран экран прямо сейчас. Времени здесь нет намеренно: остаток
  // до выхода меняется каждую секунду, а перерисовывать раздел ради него не
  // нужно — часы досчитывают на месте.
  const raid = data.raid;
  const lobby = data.lobby;
  const gate = data.gate || {};
  return JSON.stringify([
    bossOpen,
    data.can_fight,
    [gate.open, gate.won, gate.spent, gate.passes, gate.window],
    raid && [
      raid.id, raid.wave, raid.resting, raid.finished, raid.acted, raid.alive,
      raid.log.length,
      // Вся банда, а не один босс: пока у неё падает шестой из пяти,
      // «здоровье босса» не меняется вовсе, и табло замирало бы на
      // первой волне
      (raid.gang || [raid.boss]).map((one) => [one.hp, one.alive, one.against]),
      // Кого бьём сейчас. Цель меняется каждый ход, и без этой строки
      // подпись над кнопками оставалась бы от прошлого размена
      raid.foe && raid.foe.number,
      raid.party.map((one) => [one.user_id, one.hp, one.alive, one.acted]),
      // Шкала и заготовки. Без них нажатый приём не доезжал до экрана:
      // сервер честно списывал энергию и клал заготовку, а раздел не
      // перерисовывался — ничего из перечисленного выше от нажатия не
      // меняется, и подпись оставалась прежней до следующей волны
      raid.abilities && [
        raid.abilities.energy,
        raid.abilities.left,
        raid.abilities.tricks.map((one) => [one.code, one.armed, one.ready]),
      ],
      // Слова аналитика. Они меняются от размена к размену — он читает
      // прошлый ход босса, — а из перечисленного выше от этого не
      // меняется ничего: в чужой размен ни своя шкала, ни свои кнопки
      // не двигаются. Без этой строки подписчик до конца волны смотрел
      // бы на совет по позапрошлому ходу
      raid.scout && [
        raid.scout.attack,
        raid.scout.block,
        raid.scout.attack_tip.move,
        raid.scout.block_tip.move,
      ],
    ],
    lobby && [lobby.id, lobby.total, lobby.size, lobby.can_start],
    data.lobbies.map((one) => [one.id, one.total, one.size]),
  ]);
}

function renderRaid(data) {
  // Новая волна — намётки прошлой сбрасываем: то, что ушло судье, обратно
  // подсвечивать нечего
  const wave = data.raid ? data.raid.id + ":" + data.raid.wave : null;
  if (wave !== raidWave) {
    raidWave = wave;
    raidDraft = { attacks: {}, block: null };
  }
  if (data.raid && data.raid.finished && !raidWasOver) catchUp();
  raidWasOver = Boolean(data.raid && data.raid.finished);
  raidData = data;
  // Частоту опроса подбираем под то, что на экране: бой идёт — две
  // секунды, пусто — десять. Делаем это после ответа, а не до: до него
  // неизвестно, началось ли что-нибудь
  if (raidTimer) armRaidPoll(raidPollRate(data));

  // Сцена — до перерисовки панели: размен приходит вместе с новым
  // здоровьем, и начаться она обязана с тех полос, какие были до
  // удара. Пока она доигрывает, панель остаётся той, какую человек
  // видел: иначе урон оказался бы на экране раньше удара, которым его
  // нанесли
  if (data.raid) raidScenePlay(data.raid);
  else sceneStop(raidScene);
  if (data.raid && scenePlaying(raidScene)) {
    raidScene.awaits = true;
    return;
  }
  raidScene.awaits = false;
  // Полотно только что открылось и в панели его ещё нет. Панель при
  // этом могла не измениться ничем — и тогда её сторож «ничего не
  // поменялось» оставил бы сцену за кадром: показ идёт, кадры
  // считаются, а смотреть не на что
  const fresh = raidSceneBox();
  if (fresh && !fresh.isConnected) raidPainted = null;

  // Ничего не поменялось — не трогаем экран. Опрос идёт каждые две секунды,
  // и перерисовка схлопывала бы под пальцем открытый список, гасила фокус и
  // сбрасывала прокрутку. Часы в объявлениях тикают отдельно, сами.
  const shape = raidShape(data);
  const body = el("raid-body");
  if (shape === raidPainted && body.firstChild) return;
  raidPainted = shape;
  body.textContent = "";
  if (data.kind) {
    body.appendChild(raidHead(data.kind));
    // Под «i» — весь состав: в казино один босс, на стадионе вся банда
    if (bossOpen) (data.roster || []).forEach(
      (one) => body.appendChild(bossStats(one))
    );
  }
  if (data.raid) {
    el("raid-note").textContent = "";
    body.appendChild(raidPanel(data));
  } else if (data.lobby) {
    el("raid-note").textContent = "Отряд собирается. Ждём остальных.";
    body.appendChild(raidLobby(data.lobby, true));
  } else {
    el("raid-note").textContent = data.can_fight
      ? "Собери отряд или влезь в чужой."
      : "Здоровье не то — сначала отдышись.";
    body.appendChild(raidOpenForm(data));
    data.lobbies.forEach((lobby) => body.appendChild(raidLobby(lobby, false)));
  }
}

function raidHead(kind) {
  // «Ограбление Босса Казино (i)» — заголовок и всё о нём
  const box = document.createElement("div");
  box.className = "raid-head";
  const title = document.createElement("h2");
  title.className = "shelf-head";
  title.textContent = kind.title;
  box.appendChild(title);

  const info = document.createElement("button");
  info.type = "button";
  info.className = "info-btn";
  info.id = "boss-info";
  info.textContent = "i";
  info.title = kind.alone
    ? "Характеристики босса"
    : kind.clones
      ? "Характеристики солдата"
      : "Состав банды";
  info.addEventListener("click", () => {
    bossOpen = !bossOpen;
    renderRaid(raidData);
  });
  box.appendChild(info);

  // Рассказ о рейде — под заголовком, во всю ширину: что это за дело, с
  // кем драться и когда пускают. Числа боец видит ниже, в условиях
  if (kind.story) {
    const story = document.createElement("p");
    story.className = "raid-story";
    story.textContent = kind.story;
    box.appendChild(story);
  }
  return box;
}

function bossStats(boss) {
  const box = document.createElement("div");
  box.className = "boss-stats";

  // В банде карточек несколько, и без заголовка они слипаются в одну
  // простыню: чья кукла и чьи числа, видно только по имени
  if (!boss.alone) {
    const who = document.createElement("h3");
    who.className = "shelf-head";
    who.textContent = boss.emoji + " " + boss.title;
    box.appendChild(who);
  }

  // Кукла босса — тем же кодом, что и карточка бойца: аватар в середине,
  // слоты по бокам, под пустыми — подложки.
  //
  // Под куклой ничего не пишем. Прежде тут стояли две строки — повадка
  // противника и объяснение, как он подстраивается под отряд, — но про
  // сам рейд теперь рассказывает его рассказ под заголовком, а здесь
  // место для чисел: уровень, здоровье, урон, броня
  if (boss.slots) box.appendChild(sheetDoll(boss));

  const rows = document.createElement("div");
  rows.className = "boss-rows";
  const add = (label, value) => {
    const row = document.createElement("p");
    row.className = "boss-row";
    const name = document.createElement("span");
    name.textContent = label;
    const val = document.createElement("b");
    val.textContent = value;
    row.appendChild(name);
    row.appendChild(val);
    rows.appendChild(row);
  };
  add("Уровень", String(boss.level));
  add("Класс", boss.fclass_emoji + " " + boss.fclass);
  add("Здоровье", String(boss.max_hp));
  add(
    "Удар " + boss.weapon_icon + " " + boss.weapon,
    boss.damage[0] + "–" + boss.damage[1]
  );
  add("💪 Сила", String(boss.stats.strength));
  add("🤸 Проворство", String(boss.stats.agility));
  add("🔮 Интуиция", String(boss.stats.intuition));
  add("🫀 Выносливость", String(boss.stats.endurance));
  add("🎯 Точность", boss.combat.accuracy + "%");
  add("🌀 Уворот", boss.combat.dodge_chance + "%");
  add("💥 Крит", boss.combat.crit_chance + "%");
  add("🚫 Антикрит", boss.combat.anticrit + "%");
  add("🔄 Контрудар", boss.combat.counter_chance + "%");
  add("🪨 Сопротивление", boss.combat.resist + "%");
  add("🗡 Пробивание", boss.combat.penetration + "%");
  add("🛡🩸 Держит блок", boss.combat.block_hold + "%");
  boss.armor.forEach((zone) => {
    if (zone.max) add(zone.emoji + " Броня: " + zone.title, zone.min + "–" + zone.max);
  });
  box.appendChild(rows);
  return box;
}

async function raidTicket(gate, what) {
  // Окно согласия на вход в подвал. Пропуск есть — тратим его; пропуска
  // нет — покупаем тут же, одним «Подтвердить»; окно уже оплачено — не
  // спрашиваем вовсе.
  if (gate.spent) return { go: true, buy: false };
  if (gate.passes > 0) {
    const ok = await askConfirm(
      gate.pass_emoji + " " + what,
      "Вы используете " + gate.pass_title + " из инвентаря. Останется: " +
        (gate.passes - 1)
    );
    return { go: ok, buy: false };
  }
  if (!gate.can_afford) {
    popup(
      "Нужен " + gate.pass_title,
      "В инвентаре пусто, и на счету меньше " + gate.pass_price +
        " 💰. Купить его можно в лавке клуба, раздел «Прочее»."
    );
    return { go: false, buy: false };
  }
  const ok = await askConfirm(
    gate.pass_emoji + " " + what,
    "В инвентаре нет пропусков. Купить " + gate.pass_title + " за " +
      gate.pass_price + " кредитов и войти?",
    "Купить и войти"
  );
  return { go: ok, buy: true };
}

async function raidEnter(gate, what, payload) {
  const answer = await raidTicket(gate, what);
  if (!answer.go) return;
  raidAction({ ...payload, buy: answer.buy });
}

function raidOpenForm(data) {
  const gate = data.gate || {};
  const kind = data.kind || {};
  const box = document.createElement("div");
  box.className = "fight-open";

  const line = document.createElement("p");
  line.className = "fight-line";
  line.textContent = gate.open
    ? "Открыто " + gate.window + "."
    : "Закрыто. Пускают " + gate.schedule + ".";
  box.appendChild(line);

  const note = document.createElement("p");
  note.className = "fight-row-note";
  note.textContent = gate.won
    ? "Своё в это окно ты уже взял. Следующее — " + gate.next_window + "."
    : gate.spent
      ? "Пропуск за это окно отдан — заходи хоть до самого конца."
      : gate.open
        ? gate.pass_emoji + " " + gate.pass_title + ", в инвентаре: " +
          (gate.passes || 0) + " шт."
        : "Ближайшее окно " + gate.next_window + ".";
  box.appendChild(note);

  // Чем рейд встречает: сколько противников и растёт ли их число с
  // отрядом. Без этой строки «сложный» рейд выглядел бы как обычный
  const terms = document.createElement("p");
  terms.className = "fight-row-note";
  terms.textContent = kind.alone
    ? "Босс подстроится под отряд и будет выше него на четыре уровня."
    : "Против отряда выходит " + kind.foes + " " +
      plural(kind.foes, "человек", "человека", "человек") + " " +
      kind.foe_level + "-го уровня" +
      (kind.grows ? ", и ещё по одному за каждого бойца сверх " +
        kind.min_party + "." : ".") +
      " Нужно собрать хотя бы " + kind.min_party + ".";
  box.appendChild(terms);

  const btn = document.createElement("button");
  btn.type = "button";
  btn.id = "raid-open";
  btn.className = "btn neon wide";
  btn.textContent = "🩸 Собрать отряд";
  btn.disabled = !data.can_fight || !gate.open || gate.won;
  btn.addEventListener("click", () =>
    raidEnter(gate, "Собрать отряд", { action: "open" })
  );
  box.appendChild(btn);
  return box;
}

function raidLobby(lobby, mine) {
  const box = document.createElement("div");
  box.className = "fight-card";
  const head = document.createElement("p");
  head.className = "fight-line";
  head.textContent =
    lobby.boss.emoji + " " + lobby.boss.title + " — отряд " +
    lobby.total + "/" + lobby.size;
  if (lobby.total < lobby.min_party) {
    head.textContent += " (нужно " + lobby.min_party + ")";
  }
  box.appendChild(head);

  const names = document.createElement("p");
  names.className = "fight-row-note";
  names.textContent = lobby.members
    .map((row) => row.name + " [" + row.level + "]")
    .join(", ");
  box.appendChild(names);
  box.appendChild(lobbyClock(lobby));

  // Не ждать отсчёта может только созвавший — и только когда отряд собран
  // хотя бы наполовину боеспособно
  if (lobby.mine && lobby.can_start) {
    const go = document.createElement("button");
    go.type = "button";
    go.id = "raid-start-now";
    go.className = "btn wide spaced";
    go.textContent = "⚔️ Начать сейчас";
    go.addEventListener("click", () => raidAction({ action: "go" }));
    box.appendChild(go);
  }

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = mine ? "btn secondary wide" : "btn neon wide";
  btn.textContent = mine ? "Выйти из отряда" : "🩸 В отряд";
  btn.addEventListener("click", () => {
    if (mine) {
      raidAction({ action: "leave" });
      return;
    }
    raidEnter((raidData && raidData.gate) || {}, "В отряд", {
      action: "join",
      lobby_id: lobby.id,
    });
  });
  box.appendChild(btn);
  return box;
}

function raidPanel(data) {
  const raid = data.raid;
  const box = document.createElement("div");
  box.className = "fight-panel";

  // Номер волны с экрана убран: он ни на что не влияет, а стоял над
  // шкалами здоровья — тем единственным, на что в бою смотрят не
  // отрываясь. Передышку и конец рейда говорим по-прежнему: это не
  // счёт, а состояние, и от него зависит, чего ждать
  const said = raid.finished
    ? "🔔 Рейд окончен"
    : raid.resting
      ? "😮‍💨 Передышка"
      : "";
  if (said) {
    const head = document.createElement("p");
    head.className = "fight-round";
    head.textContent = said;
    box.appendChild(head);
  }
  box.appendChild(raidBoard(raid));

  // Сцена — под табло: шкалы всего отряда человек смотрит поверх
  // своего боя, а не вместо него. Чужие размены на сцену не выходят,
  // их бой остаётся словами в журнале. Нет нарисованной линии у
  // противника — нет и сцены: табло честнее выдуманной фигуры
  const scene = raidSceneBox();
  if (scene) box.appendChild(scene);

  if (raid.finished) {
    box.appendChild(raidFinish(raid));
  } else if (!raid.alive) {
    const out = document.createElement("p");
    out.className = "fight-line";
    out.textContent = "Тебя вынесли. Отряд дерётся дальше.";
    box.appendChild(out);
  } else if (raid.resting) {
    const rest = document.createElement("p");
    rest.className = "fight-line";
    rest.textContent = "Отряд переводит дух. Следующая волна вот-вот.";
    box.appendChild(rest);
    box.appendChild(autoRow(null, raid, raidAction));
    box.appendChild(restingTricks(raid));
  } else if (raid.acted) {
    const wait = document.createElement("p");
    wait.className = "fight-line";
    wait.textContent = "Удар засчитан. Ждём остальных.";
    box.appendChild(wait);
    // Выключатель остаётся на виду и после удара: иначе выключить
    // автобой будет негде — он снова ударит раньше, чем вернётся ряд
    box.appendChild(autoRow(null, raid, raidAction));
    // Шкала остаётся на виду: в рейде между ходом и разменом проходит вся
    // волна, и если панель убрать, боец так и не увидит, куда делась
    // энергия и сработала ли заготовка
    box.appendChild(restingTricks(raid));
  } else {
    box.appendChild(raidTurnForm(data));
  }

  if (raid.log.length) box.appendChild(raidLog(raid));
  return box;
}

// Доска боя — две колоды, по колоде на сторону, и обе лежат на нижнем
// краю. Верхняя карта колоды — та, что ближе всех к смотрящему, — лежит
// у самого низа и во всю величину: слева это ты, справа тот, с кем ты
// дерёшься сейчас. Следующая карта колоды выглядывает из-под неё сверху,
// за ней третья, и так вверх по экрану: чем глубже карта в колоде, тем
// выше она стоит и тем меньше её видно — только верхний край с именем и
// шкалой.
//
// Колода противников крутится вместе с очередью: верхней становится тот,
// с кем размен идёт сейчас, за ним — следующий по кругу, и так до конца
// колоды, после чего круг начинается заново.
//
// Павшие ложатся глубже всех, то есть в самом верху экрана: помочь и
// добить можно только живых, а павший посреди колоды каждый раз сбивает
// счёт.
//
// Раньше обе стороны стояли списками во всю высоту, и десять карточек
// отряда выдавливали с экрана кнопки хода. Колода показывает каждого, но
// одной строкой.
function raidBoard(raid) {
  const box = document.createElement("div");
  box.className = "raid-board";
  const party = raid.party || [];
  const you = party.find((member) => member.you) || party[0] || null;
  const foes = raid.gang || (raid.boss ? [raid.boss] : []);
  const foe = currentFoe(raid, foes);

  const mates = party.filter((member) => !samePlace(member, you, "user_id"));
  box.appendChild(
    deckOf("raid-mates", mateCards(mates), you ? youCard(you) : null)
  );
  const swords = document.createElement("p");
  swords.className = "versus";
  swords.textContent = "⚔️";
  box.appendChild(swords);
  box.appendChild(
    deckOf(
      "raid-foes",
      foeCards(inTurnOrder(foes, foe)),
      foe ? bossCard(foe, true) : null
    )
  );
  return box;
}

// Колода противников в порядке очереди: сразу за текущим идёт тот, на
// кого размен перейдёт следующим, и так по кругу. Сам текущий из колоды
// уходит — он лежит сверху крупной картой.
//
// Круг здесь тот же, что и в бою (`next_foe` в службе): он идёт по
// порядку, в котором банда выставляет своих, и перешагивает павших.
// Поэтому достаточно провернуть список до текущего — дальше очередь
// совпадает сама собой.
function inTurnOrder(foes, current) {
  const at = foes.findIndex((one) => samePlace(one, current, "number"));
  const ring = at < 0 ? foes.slice() : foes.slice(at).concat(foes.slice(0, at));
  return ring.filter((one) => !samePlace(one, current, "number"));
}

// Тот же боец, что и в крупной карточке? Сравниваем по номеру, а не по
// самому объекту: сервер собирает цель и табло по отдельности, и это две
// разные записи с одинаковым содержимым. По объектам своего соперника
// видно было бы дважды — и крупно, и в стопке.
function samePlace(one, other, key) {
  return Boolean(one) && Boolean(other) && one[key] === other[key];
}

// С кем смотрящий стоит прямо сейчас. В банде это его цель, и сервер
// называет её сам; в казино противник один — он и есть текущий. Цель
// добили, а новая ещё не вышла — показываем первого живого: пустое место
// на этой половине экрана читалось бы как «рейд кончился».
function currentFoe(raid, foes) {
  if (raid.foe) return raid.foe;
  return foes.find((one) => one.alive) || foes[0] || null;
}

// Карточка смотрящего: крупная, как и карточка его соперника. Урон тут
// не для красоты — по нему считают, кому достанется вещь с банды.
function youCard(member) {
  const box = document.createElement("div");
  box.className = "raid-you" + (member.alive ? "" : " down");
  const name = document.createElement("p");
  name.className = "fight-name";
  name.textContent =
    (member.alive ? (member.acted ? "✅ " : "⏳ ") : "💀 ") +
    member.emoji + " " + member.name + " [" + member.level + "]" +
    (member.you ? " — ты" : "");
  const hp = document.createElement("p");
  hp.className = "fight-hp";
  hp.textContent = member.hp + "/" + member.max_hp + " · урона " +
    member.damage_dealt;
  box.appendChild(name);
  box.appendChild(hp);
  box.appendChild(fightBar(member));
  return box;
}

// Карточка соперника: сначала лицо, под ним имя и шкала. Порядок именно
// такой — на кого смотрят, то и сверху, а числа читают уже под ним.
// Рамка синяя у того, с кем стоишь, серая у всех остальных: подпись
// «твой» для этого была лишней, рамку видно быстрее слова.
function bossCard(boss, withFace) {
  const box = document.createElement("div");
  box.className = "boss-card";
  if (!boss.alive) box.classList.add("dropped");
  if (withFace) box.classList.add("mine");

  if (withFace && boss.image) {
    const img = document.createElement("img");
    img.className = "boss-face";
    img.src = boss.image;
    img.alt = boss.title;
    img.loading = "lazy";
    img.decoding = "async";
    img.addEventListener("error", () => img.remove());
    box.appendChild(img);
  }

  const name = document.createElement("p");
  name.className = "fight-name";
  name.textContent = boss.emoji + " " + boss.title + " [" + boss.level + "]";
  box.appendChild(name);
  const hp = document.createElement("p");
  hp.className = "fight-hp";
  hp.textContent = boss.alive ? boss.hp + "/" + boss.max_hp : "💀 готов";
  box.appendChild(hp);
  if (boss.alive) box.appendChild(fightBar(boss));
  return box;
}

// Стопка: карточки лежат внахлёст, и у каждой видна верхняя часть — имя
// и шкала. Больше в стопке и не нужно: по ней смотрят, кто ещё держится,
// а не чем он одет.
// Колода одной стороны: карты снизу вверх. Верхняя карта колоды лежит у
// самого низа и во всю величину, под ней (то есть выше на экране) вторая,
// за ней третья — и чем глубже карта в колоде, тем выше она на экране.
//
// Поэтому список карт и разворачивается: в разметке первой идёт самая
// глубокая. Порядок в разметке — это и порядок слоёв: каждая следующая
// карта рисуется поверх предыдущей и прячет у неё низ, оставляя на виду
// верхний край с именем и шкалой. Положи их в прямом порядке — и колода
// ляжет лицом вниз: прятался бы верх карты, а не низ.
function deckOf(kind, peeks, top) {
  const box = document.createElement("div");
  box.className = "raid-deck " + kind;
  peeks.slice().reverse().forEach((card) => box.appendChild(card));
  if (top) box.appendChild(top);
  return box;
}

// Живые сверху, павшие вниз: помочь можно только тем, кто ещё дерётся, а
// павший в середине стопки каждый раз сбивает счёт. Сортировка
// устойчивая, поэтому порядок внутри половины остаётся прежним.
function byTheLiving(crowd) {
  return crowd.slice().sort((one, other) => Number(other.alive) - Number(one.alive));
}

function stackCard(kind, alive) {
  const card = document.createElement("div");
  card.className = "stack-card " + kind + (alive ? "" : " down");
  return card;
}

// Голова карточки в стопке: имя слева, остаток справа. Двумя строками, а
// не тремя, — иначе стопка из двенадцати займёт весь экран.
function stackHead(card, title, note) {
  const head = document.createElement("div");
  head.className = "stack-head";
  const name = document.createElement("p");
  name.className = "fight-name";
  name.textContent = title;
  const hp = document.createElement("p");
  hp.className = "fight-hp";
  hp.textContent = note;
  head.appendChild(name);
  head.appendChild(hp);
  card.appendChild(head);
}

// Готов ли боец к ходу. В рейде это `acted` — удар уже отправлен; в
// командном бою `ready` — то же самое другим словом
function mateMark(member) {
  if (!member.alive) return "💀 ";
  return (member.acted || member.ready) ? "✅ " : "⏳ ";
}

// Карты отряда, в порядке колоды: сразу за верхней идёт ближайший
// союзник, павшие ложатся глубже всех
function mateCards(party) {
  return byTheLiving(party).map((member) => {
    const card = stackCard("mate", member.alive);
    stackHead(
      card,
      mateMark(member) + member.emoji + " " + member.name,
      member.alive ? member.hp + "/" + member.max_hp : "выбыл"
    );
    card.appendChild(fightBar(member));
    return card;
  });
}

function foeCards(foes) {
  return byTheLiving(foes).map((foe) => {
    const card = stackCard("foe", foe.alive);
    stackHead(
      card,
      (foe.alive ? "" : "💀 ") + foe.emoji + " " + foe.title,
      foe.alive ? foe.hp + "/" + foe.max_hp : "готов"
    );
    card.appendChild(fightBar(foe));
    return card;
  });
}

// Шкала и заготовки, пока ход уже сделан: смотреть можно, нажимать
// нечего. Приём жмут перед ударом, и разрешать это после «Вперёд» значило
// бы заряжать вслепую в следующую волну
function restingTricks(state) {
  const panel = abilityPanel(state && state.abilities, () => {});
  if (!panel) return document.createDocumentFragment();
  panel.classList.add("watching");
  panel.querySelectorAll(".trick").forEach((card) => {
    card.disabled = true;
  });
  // «За ход осталось приёмов: 3» над кнопками, которые не нажимаются, —
  // обещание, которого панель сейчас не держит. Говорим, как есть
  const note = panel.querySelector(".energy-note");
  if (note) note.textContent = "Ход уже сделан — заготовки ждут размена.";
  return panel;
}

function raidHands(data) {
  return (data.raid && data.raid.hands) || [{ hand: 0, icon: "👊", title: "Кулаки" }];
}

function raidReady(hands) {
  return Boolean(raidDraft.block) && hands.every((row) => raidDraft.attacks[row.hand]);
}

function raidAim(foe) {
  // В казино босс один, и подпись «бьём его» ничего не добавляет
  if (!foe || !foe.alive) return null;
  const line = document.createElement("p");
  line.className = "raid-aim";
  line.textContent = "Бьём: " + foe.emoji + " " + foe.title +
    " [" + foe.hp + "/" + foe.max_hp + "]";
  return line;
}

function raidTurnForm(data) {
  const box = document.createElement("div");
  box.className = "turn-form";
  const hands = raidHands(data);
  const blocks = (data.raid && data.raid.blocks) || data.blocks;

  // Кого бьём сейчас — строкой над кнопками, и первой: цель в банде
  // меняется каждый ход, и нажимать удар, не зная, по кому, нельзя
  const aim = raidAim(data.raid && data.raid.foe);
  if (aim) box.appendChild(aim);

  const tricks = abilityPanel(data.raid && data.raid.abilities, (trick) =>
    useAbility("api/raid", trick, renderRaid)
  );
  if (tricks) box.appendChild(tricks);

  // Совет — строкой над кнопками: одно действие и одно число, его
  // читают перед самым нажатием
  const tips = tipsRow(data.raid && data.raid.scout);
  if (tips) box.appendChild(tips);

  box.appendChild(
    zoneColumns(hands, data.attacks, blocks, () => raidDraft, "raid", paintRaidDraft)
  );

  const go = document.createElement("button");
  go.type = "button";
  go.id = "raid-go";
  go.className = "btn neon wide";
  go.textContent = "Вперёд!";
  go.disabled = !raidReady(hands);
  go.addEventListener("click", () => {
    const move = { action: "turn", attacks: raidDraft.attacks, block: raidDraft.block };
    raidDraft = { attacks: {}, block: null };
    raidAction(move);
  });
  box.appendChild(
    autoRow(go, data.raid, raidAction, "raid:" + data.raid.id + ":" + data.raid.wave)
  );

  // Разбор повадок — под кнопками и свёрнутый. Он длинный, а место над
  // кнопками занято тем, ради чего сюда смотрят: шкалами и советом.
  // Кому нужен весь разбор — развернёт, и он таким и останется
  const scout = scoutPanel(data.raid && data.raid.scout);
  if (scout) box.appendChild(scout);
  return box;
}

function paintRaidDraft() {
  document.querySelectorAll("#club-raid .zone").forEach((label) => {
    const dot = label.querySelector("input");
    label.classList.toggle("on", Boolean(dot && dot.checked));
  });
  const go = el("raid-go");
  if (go) go.disabled = !raidReady(raidHands(raidData || {}));
}

function raidFinish(raid) {
  const box = document.createElement("div");
  box.className = "fight-finish";
  (raid.summary || []).forEach((said) => {
    if (!said) return;
    const line = document.createElement("p");
    line.className = "log-line";
    line.textContent = said;
    box.appendChild(line);
  });
  const close = document.createElement("button");
  close.type = "button";
  close.className = "btn neon wide";
  close.textContent = "Завершить рейд";
  close.addEventListener("click", () => raidAction({ action: "done" }));
  box.appendChild(close);
  return box;
}

function raidLog(raid) {
  const box = document.createElement("div");
  box.className = "fight-log";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Ход рейда";
  box.appendChild(head);
  // Свежее сверху — и между разменами, и внутри размена. Размены и
  // раньше шли от нового к старому, а вот строки внутри одного
  // оставались в прямом порядке: лента читалась то вниз, то вверх, и в
  // волне на десять бойцов понять, что было позже, не получалось
  raid.log.slice().reverse().forEach((turn) => judgeLines(turn, box, true));
  return box;
}

// ---------- групповой бой ----------
//
// Команда на команду или мясорубка. Состав собирают здесь же или в ветке
// группы, а дерутся только тут: набор кнопок у каждого свой — по оружию и
// щиту. Раунд считается, когда нажали все, кому в этом ходу досталась пара.

let battleData = null;
let battleTimer = null;
let battleWasOver = false;
let battleBusy = false;
let battleDraft = { attacks: {}, block: null };
let battleRound = null;

function startWatchingBattle() {
  if (battleTimer) return;
  loadBattle();
  battleTimer = setInterval(loadBattle, 2000);
  // Часы тикают чаще, чем ходит опрос: секунда на экране должна быть
  // секундой. Часы те же, что у сбора в подвал
  if (!raidClock) raidClock = setInterval(paintClocks, 250);
}

function stopWatchingBattle() {
  if (!battleTimer) return;
  clearInterval(battleTimer);
  battleTimer = null;
  autoForget();
  // Ушли с экрана — сцену гасим, и бой для неё начинается заново:
  // вернувшись, человек смотрит живой размен, а не те, что прошли без
  // него
  sceneStop(partyScene);
  partyScene.battle = null;
}

async function loadBattle() {
  try {
    const response = await fetch("api/battle", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (response.status === 404) {
      el("battle-note").textContent = "Сначала заведи бойца в личке бота.";
      return;
    }
    if (!response.ok) throw new Error("Клуб не отвечает.");
    renderBattle(await response.json());
  } catch (error) {
    el("battle-note").textContent = error.message;
  }
}

async function battleAction(payload) {
  if (battleBusy) return;
  battleBusy = true;
  // Всё, что между поднятым флагом и `finally`, обязано лежать внутри `try`:
  // иначе любой бросок оставляет флаг поднятым, и кнопки замолкают навсегда
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/battle", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const body = await response.json();
    if (!response.ok) {
      popup("Отряд", body.error || "Не вышло.");
      return;
    }
    renderBattle(body);
  } catch (error) {
    popup("Отряд", error.message);
  } finally {
    battleBusy = false;
  }
}

function renderBattle(data) {
  battleData = data;
  // Сцена своей пары — до перерисовки: размен приходит вместе с новой
  // парой и новым здоровьем, и начаться сцена обязана с тех полос,
  // какие были до удара
  const fresh = data.battle ? partyFresh(data.battle) : [];
  if (data.battle) partyScenePlay(data.battle);
  if (data.battle && scenePlaying(partyScene)) {
    partyScene.awaits = true;
    return;
  }
  partyScene.awaits = false;
  // Свежий размен только что ушёл на сцену: панель остаётся той, какую
  // человек видел, — иначе здоровье и новая пара оказались бы на
  // экране раньше удара, которым всё это случилось
  paintBattle(fresh.length && battleShown ? battleShown : data);
}

// Что панель показывает сейчас. По нему она и перерисовывается, пока
// сцена доигрывает размен
let battleShown = null;

function paintBattle(data) {
  battleShown = data;
  // Новый раунд — намётки прошлого сбрасываем
  const round = data.battle ? data.battle.id + ":" + data.battle.round : null;
  if (round !== battleRound) {
    battleRound = round;
    battleDraft = { attacks: {}, block: null };
  }
  if (data.battle && data.battle.finished && !battleWasOver) catchUp();
  battleWasOver = Boolean(data.battle && data.battle.finished);
  // Часы сбора помним по его номеру: сбор ушёл — и память о нём не нужна
  const live = [data.lobby].concat(data.lobbies || []).filter(Boolean);
  const ids = live.map((one) => String(one.id));
  Object.keys(battleClocks).forEach((id) => {
    if (!ids.includes(id)) delete battleClocks[id];
  });
  const body = el("battle-body");
  body.textContent = "";
  if (data.battle) {
    el("battle-note").textContent = "";
    body.appendChild(battlePanel(data));
  } else if (data.lobby) {
    el("battle-note").textContent = "Состав собирается. Ждём остальных.";
    body.appendChild(battleLobby(data.lobby, true));
  } else {
    el("battle-note").textContent = data.can_fight
      ? "Собери состав или влезь в чужой."
      : "Здоровье не то — сначала отдышись.";
    // Чужие сборы — над кнопкой: влезть в готовый состав быстрее, чем
    // собрать свой, и то, что уже ждёт гонга, не должно лежать под
    // формой на пять вопросов
    data.lobbies.forEach((lobby) => body.appendChild(battleLobby(lobby, false)));
    body.appendChild(battleOpenBlock(data));
  }
}

// Что выбрано в форме сбора: чем дерутся, сколько зовут, какого
// уровня и сколько ждут. Живёт между перерисовками — ответ ручки
// приходит каждые пару секунд, и сбрасывать выбор на каждом было бы
// издевательством
const battleForm = {
  kind: "team",
  mode: "armed",
  size: 3,
  levels: "near",
  wait: 5,
};

/** Открыта ли форма сбора. Пока закрыта — на экране одна кнопка.
 *
 * Форма на пять вопросов стояла развёрнутой всегда и занимала экран
 * целиком, а чужие сборы лежали под ней. Между тем собирают свой бой
 * реже, чем влезают в чужой: сначала кнопка, форма — по нажатию.
 */
let battleFormOpen = false;

/** Свой сбор: кнопка «Создать бой», а под ней — форма, если открыта. */
function battleOpenBlock(data) {
  const box = document.createElement("div");
  box.className = "fight-open";

  const open = document.createElement("button");
  open.type = "button";
  open.className = "btn neon wide" + (battleFormOpen ? " secondary" : "");
  open.textContent = battleFormOpen ? "Свернуть" : "➕ Создать бой";
  open.disabled = !data.can_fight && !battleFormOpen;
  open.addEventListener("click", () => {
    battleFormOpen = !battleFormOpen;
    renderBattle(battleData);
  });
  box.appendChild(open);

  if (battleFormOpen) box.appendChild(battleOpenForm(data));
  return box;
}

/** Форма сбора: четыре вопроса и одна кнопка.

    Раньше тут стояли четыре готовые кнопки — «командный на 2», «на 5»
    и столько же для королевской битвы, — и всё остальное решалось за
    игрока: оружие, уровни и срок сбора. Теперь спрашиваем. */
function battleOpenForm(data) {
  const box = document.createElement("div");
  box.className = "fight-form";

  const line = document.createElement("p");
  line.className = "fight-line";
  line.textContent =
    "Командный бой — сторона на сторону, королевская битва — каждый сам "
    + "за себя, и выигрывает последний на ногах.";
  box.appendChild(line);

  // Чем дерутся и какой это бой
  box.appendChild(formRow("Бой", (data.kinds || []).map((one) => ({
    code: one.code,
    title: one.emoji + " " + one.title,
  })), "kind", () => renderBattle(battleData)));
  box.appendChild(formRow("Чем", (data.modes || []).map((one) => ({
    code: one.code,
    title: one.emoji + " " + one.title,
  })), "mode"));

  // Сколько бойцов: у команды — с каждой стороны, у королевской — всего
  const kind = (data.kinds || []).find((one) => one.code === battleForm.kind)
    || { min: 2, max: 10 };
  const sizes = [];
  for (let size = kind.min; size <= kind.max; size += 1) {
    sizes.push({ code: size, title: String(size) });
  }
  if (battleForm.size < kind.min) battleForm.size = kind.min;
  if (battleForm.size > kind.max) battleForm.size = kind.max;
  box.appendChild(formRow(
    battleForm.kind === "team" ? "С каждой стороны" : "Бойцов", sizes, "size"
  ));

  box.appendChild(formRow("Уровень соперников",
    (data.levels || []).map((one) => ({ code: one.code, title: one.title })),
    "levels"));
  box.appendChild(formRow("На сбор",
    (data.waits || []).map((one) => ({ code: one.minutes, title: one.title })),
    "wait"));

  const note = document.createElement("p");
  note.className = "fight-row-note";
  const level = (data.levels || []).find((one) => one.code === battleForm.levels);
  note.textContent =
    (level ? level.note + " " : "")
    + "Время вышло, а с каждой стороны есть хоть один — гонг.";
  box.appendChild(note);

  const go = document.createElement("button");
  go.type = "button";
  go.className = "btn neon wide";
  go.textContent = "⚔️ Собрать состав";
  go.disabled = !data.can_fight;
  go.addEventListener("click", () => battleAction({
    action: "open",
    kind: battleForm.kind,
    mode: battleForm.mode,
    size: battleForm.size,
    levels: battleForm.levels,
    wait: battleForm.wait,
  }));
  box.appendChild(go);
  return box;
}

/** Строка выбора: подпись и чипы. Выбранный горит, нажатый меняет. */
function formRow(label, options, field, after) {
  const row = document.createElement("div");
  row.className = "form-row";
  const name = document.createElement("span");
  name.className = "form-label";
  name.textContent = label;
  row.appendChild(name);

  const chips = document.createElement("div");
  chips.className = "bubbles";
  options.forEach((one) => {
    chips.appendChild(chip(one.title, battleForm[field] === one.code, () => {
      battleForm[field] = one.code;
      if (after) after();
      else renderBattle(battleData);
    }));
  });
  row.appendChild(chips);
  return row;
}

function battleLobby(lobby, mine) {
  const box = document.createElement("div");
  box.className = "fight-card";
  const head = document.createElement("p");
  head.className = "fight-line";
  head.textContent =
    lobby.emoji + " " + lobby.kind_title + " " + lobby.mode.emoji + " — " +
    lobby.total + "/" + lobby.capacity +
    " · уровни " + lobby.min_level + "–" + lobby.max_level;
  box.appendChild(head);

  // Часы до гонга с полосой: сбор ждёт ровно столько, сколько назначил
  // созвавший, и ждать вслепую нечестно — по ним и решают, успеешь ли
  box.appendChild(lobbyCountdown(lobby));

  // Командный бой — два столбца, по стороне в каждом: так видно, куда
  // тебя зовут и кого там уже набрали. Сплошной строкой стороны
  // читались одна за другой, и выбирать приходилось по надписи кнопки
  const sides = document.createElement("div");
  sides.className = "lineup" + (lobby.kind === "team" ? "" : " single");
  lobby.teams.forEach((team) => {
    sides.appendChild(lineupSide(lobby, team, mine));
  });
  box.appendChild(sides);

  if (mine || lobby.joined) {
    box.appendChild(
      button("Выйти из состава", {
        secondary: true,
        onClick: () => battleAction({ action: "leave" }),
      })
    );
  }
  return box;
}

/** Столбец стороны: кто в ней стоит и кнопка «В команду» под списком. */
function lineupSide(lobby, team, mine) {
  const col = document.createElement("section");
  // Цвет стороны приглушённый: он подсказывает, где чьё, а не кричит
  col.className = "lineup-side " + (team.team ? "blue" : "red");

  const head = document.createElement("p");
  head.className = "lineup-head";
  head.textContent = lobby.kind === "team"
    ? team.title + " · " + (lobby.size - team.free) + "/" + lobby.size
    : "Записались · " + lobby.total + "/" + lobby.size;
  col.appendChild(head);

  const rows = document.createElement("div");
  rows.className = "lineup-rows";
  team.members.forEach((one) => {
    const own = one.user_id === viewerId();
    rows.appendChild(lineupRow(one, false));
    // Боец отряда стоит строкой под хозяином: в бою он дерётся
    // наравне с человеком и место на стороне занимает своё. В своей
    // строке у него крестик — пока гонга нет, хозяин переигрывает
    // свой столбец, и место бойца освобождает у себя же
    (one.squad || []).forEach((npc) => {
      rows.appendChild(lineupRow(npc, true, own ? "bench" : null));
    });
  });
  // Кого хозяин не взял — строкой ниже и с плюсом. Скамейка приезжает
  // только со своим сбором, и только пока на стороне есть место
  if (mine || lobby.joined) {
    (lobby.bench || []).forEach((npc) => {
      if (npc.owner_id !== viewerId()) return;
      if (mySide(lobby) !== team.team) return;
      rows.appendChild(lineupRow(npc, true, team.free > 0 ? "take" : "full"));
    });
  }
  if (!team.members.length) {
    const empty = document.createElement("p");
    empty.className = "lineup-empty";
    empty.textContent = "пусто";
    rows.appendChild(empty);
  }
  col.appendChild(rows);

  if (!(mine || lobby.joined)) {
    col.appendChild(
      button(lobby.kind === "team" ? "В команду" : "⚔️ В бой", {
        neon: true,
        disabled: team.free <= 0,
        hint: "На этой стороне мест больше нет.",
        onClick: () =>
          battleAction({ action: "join", lobby_id: lobby.id, team: team.team }),
      })
    );
  }
  return col;
}

/** Чей это экран. Номер приезжает с карточкой, и до неё состава нет. */
function viewerId() {
  return (cardData && cardData.user_id) || 0;
}

/** На какой стороне стоит смотрящий: по ней и решают, где его скамейка. */
function mySide(lobby) {
  const me = viewerId();
  const found = (lobby.teams || []).find(
    (team) => (team.members || []).some((one) => one.user_id === me)
  );
  return found ? found.team : null;
}

/** Строка состава: кто это, какого уровня и его карточка под значком.
 *
 * `act` — что с этой строкой делает хозяин: `bench` увести бойца
 * домой, `take` позвать обратно, `full` позвать некуда. Кнопка стоит
 * только у своих бойцов: чужим составом не распоряжаются.
 */
function lineupRow(one, npc, act) {
  const row = document.createElement("p");
  // Не `npc`: это имя в аппе уже занято — им зовётся нарисованный
  // бармен, и он `position: absolute`. Строка состава его правила
  // подхватывала и уезжала из столбца совсем: место на стороне
  // считалось, а имени в списке не было
  row.className = "lineup-row" + (npc ? " hired" : "")
    + (act === "take" || act === "full" ? " benched" : "");
  const said = document.createElement("span");
  said.className = "lineup-name";
  said.textContent =
    (one.emoji ? one.emoji + " " : "") + one.name
    + (one.level ? " [" + one.level + "]" : "");
  row.appendChild(said);
  row.appendChild(rivalInfo(one));
  if (act) row.appendChild(lineupHand(one, act));
  return row;
}

/** Крестик или плюс у своего бойца: увести домой или позвать обратно. */
function lineupHand(one, act) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "lineup-hand" + (act === "bench" ? " off" : "");
  btn.textContent = act === "bench" ? "✕" : "＋";
  btn.title = act === "bench" ? "Оставить дома" : "Взять в бой";
  if (act === "full") {
    btn.disabled = true;
    btn.title = "На этой стороне мест больше нет";
    return btn;
  }
  btn.addEventListener("click", () => battleAction({
    action: act === "bench" ? "bench" : "take",
    npc: one.user_id,
  }));
  return btn;
}

/** Обратный отсчёт до гонга: часы и полоса под ними.
 *
 * Часы тикают сами, от своего мига: сервер говорит, сколько осталось,
 * когда сбор впервые увидели, — дальше страница считает по часам
 * телефона и не ждёт ответа. Поэтому секунда на экране — это секунда, а
 * не «раз в два опроса».
 */
function lobbyCountdown(lobby) {
  const box = document.createElement("div");
  box.className = "lobby-wait";
  const line = document.createElement("p");
  line.className = "fight-row-note lobby-clock";
  const until = battleDeadline(lobby);
  line.dataset.until = String(until);
  line.dataset.word = "⏳ До начала: ";
  line.dataset.whole = String(Math.max(1, lobby.wait || 1));
  line.textContent = "⏳ До начала: " + clockText(leftBy(until));
  const bar = document.createElement("div");
  bar.className = "lobby-bar";
  const fill = document.createElement("div");
  fill.className = "lobby-fill";
  fill.style.width = barWidth(leftBy(until), lobby.wait);
  bar.appendChild(fill);
  box.append(line, bar);
  return box;
}

// Когда этому сбору выходить. Считается один раз — в тот миг, когда
// сбор впервые попался на глаза, — и дальше не трогается: иначе часы
// дёргались бы на каждом ответе сервера
const battleClocks = {};

function battleDeadline(lobby) {
  const known = battleClocks[lobby.id];
  if (known) return known;
  const left = lobby.seconds_left === undefined ? lobby.wait : lobby.seconds_left;
  const until = Date.now() + Math.max(0, left) * 1000;
  battleClocks[lobby.id] = until;
  return until;
}

function leftBy(until) {
  return Math.max(0, Math.round((until - Date.now()) / 1000));
}

function barWidth(left, whole) {
  const full = Math.max(1, whole || 1);
  return (Math.max(0, Math.min(1, left / full)) * 100).toFixed(1) + "%";
}

function battlePanel(data) {
  const battle = data.battle;
  const box = document.createElement("div");
  box.className = "fight-panel";

  const head = document.createElement("p");
  head.className = "fight-round";
  head.textContent = battle.finished
    ? "🔔 Бой окончен"
    : battle.emoji + " " + battle.kind_title + " — раунд " + battle.round;
  box.appendChild(head);
  box.appendChild(battleBoard(battle));

  // Сцена своей пары — под табло: шкалы всего состава человек смотрит
  // поверх своего боя, а не вместо него. Чужие пары на сцену не
  // выходят, их бой остаётся словами в журнале
  const scene = partySceneBox();
  if (scene) box.appendChild(scene);

  if (battle.finished) {
    box.appendChild(battleFinish(battle));
  } else if (!battle.alive) {
    const out = document.createElement("p");
    out.className = "fight-line";
    out.textContent = "Тебя вынесли. Остальные дерутся дальше.";
    box.appendChild(out);
  } else if (!battle.fighting) {
    const idle = document.createElement("p");
    idle.className = "fight-line";
    idle.textContent = "В этом ходу пары не досталось — ждём следующий раунд.";
    box.appendChild(idle);
    box.appendChild(autoRow(null, battle, battleAction));
  } else if (battle.acted) {
    const wait = document.createElement("p");
    wait.className = "fight-line";
    wait.textContent = "Ход засчитан. Ждём остальных.";
    box.appendChild(wait);
    // Выключатель остаётся на виду и после хода: иначе выключить
    // автобой будет негде — он снова ударит раньше, чем вернётся ряд
    box.appendChild(autoRow(null, battle, battleAction));
    box.appendChild(restingTricks(battle));
  } else {
    box.appendChild(battleTurnForm(data));
  }

  if (battle.log.length) box.appendChild(battleLog(battle));
  return box;
}

// Табло командного боя: та же доска, что и в рейде. Внизу ты и тот, с
// кем тебя свела пара этого хода, — верхние карты своих колод; выше
// остальные: слева свои, справа чужие. В бою «каждый сам за себя» своих
// нет вовсе, и слева пусто: это честно, там и правда никого.
function battleBoard(battle) {
  const box = document.createElement("div");
  box.className = "raid-board";
  const party = battle.party || [];
  const you = party.find((member) => member.you) || party[0] || null;
  const rival =
    you && you.rival_id != null
      ? party.find((member) => member.user_id === you.rival_id) || null
      : null;

  const rest = party.filter(
    (member) => member !== you && member !== rival
  );
  const ours = (member) =>
    battle.kind === "team" && you && member.team === you.team;

  box.appendChild(
    deckOf(
      "raid-mates",
      mateCards(rest.filter(ours)),
      you ? battleCard(battle, you, "raid-you") : null
    )
  );
  const swords = document.createElement("p");
  swords.className = "versus";
  swords.textContent = "⚔️";
  box.appendChild(swords);
  box.appendChild(
    deckOf(
      "raid-foes",
      mateCards(rest.filter((member) => !ours(member))),
      rival ? battleCard(battle, rival, "boss-card mine") : noRivalCard()
    )
  );
  return box;
}

// Крупная карточка командного боя. Имя с командой и уроном: в групповом
// бою по урону считают, кто вытащил раунд, и прятать его некуда.
function battleCard(battle, member, kind) {
  const box = document.createElement("div");
  box.className = kind + (member.alive ? "" : " down dropped");
  const name = document.createElement("p");
  name.className = "fight-name";
  name.textContent =
    mateMark(member) + member.emoji + " " + member.name +
    " [" + member.level + "]" +
    (battle.kind === "team" ? " · " + member.team_title : "") +
    (member.you ? " — ты" : "");
  const hp = document.createElement("p");
  hp.className = "fight-hp";
  hp.textContent = member.alive
    ? member.hp + "/" + member.max_hp + " · урона " + member.damage_dealt
    : "💀 выбыл";
  box.appendChild(name);
  box.appendChild(hp);
  if (member.alive) box.appendChild(fightBar(member));
  return box;
}

// Пары в этом ходу не досталось: место соперника всё равно занято — иначе
// доска съезжает, и непонятно, пропал соперник или пропала карточка
function noRivalCard() {
  const box = document.createElement("div");
  box.className = "boss-card empty";
  const said = document.createElement("p");
  said.className = "fight-hp";
  said.textContent = "без пары в этом ходу";
  box.appendChild(said);
  return box;
}

function battleHands(data) {
  return (
    (data.battle && data.battle.hands) || [{ hand: 0, icon: "👊", title: "Кулаки" }]
  );
}

function battleReady(hands) {
  return (
    Boolean(battleDraft.block) && hands.every((row) => battleDraft.attacks[row.hand])
  );
}

function battleTurnForm(data) {
  const box = document.createElement("div");
  box.className = "turn-form";
  const hands = battleHands(data);
  const blocks = (data.battle && data.battle.blocks) || data.blocks;

  const tricks = abilityPanel(data.battle && data.battle.abilities, (trick) =>
    useAbility("api/battle", trick, renderBattle)
  );
  if (tricks) box.appendChild(tricks);

  box.appendChild(
    zoneColumns(
      hands, data.attacks, blocks, () => battleDraft, "battle", paintBattleDraft
    )
  );

  const go = document.createElement("button");
  go.type = "button";
  go.id = "battle-go";
  go.className = "btn neon wide";
  go.textContent = "Вперёд!";
  go.disabled = !battleReady(hands);
  go.addEventListener("click", () => {
    const move = {
      action: "turn",
      attacks: battleDraft.attacks,
      block: battleDraft.block,
    };
    battleDraft = { attacks: {}, block: null };
    battleAction(move);
  });
  box.appendChild(
    autoRow(
      go, data.battle, battleAction,
      "battle:" + data.battle.id + ":" + data.battle.round
    )
  );
  return box;
}

function paintBattleDraft() {
  document.querySelectorAll("#club-battle .zone").forEach((label) => {
    const dot = label.querySelector("input");
    label.classList.toggle("on", Boolean(dot && dot.checked));
  });
  const go = el("battle-go");
  if (go) go.disabled = !battleReady(battleHands(battleData || {}));
}

function battleFinish(battle) {
  const box = document.createElement("div");
  box.className = "fight-finish";
  (battle.summary || []).forEach((said) => {
    if (!said) return;
    const line = document.createElement("p");
    line.className = "log-line";
    line.textContent = said;
    box.appendChild(line);
  });
  const close = document.createElement("button");
  close.type = "button";
  close.className = "btn neon wide";
  close.textContent = "Завершить бой";
  close.addEventListener("click", () => battleAction({ action: "done" }));
  box.appendChild(close);
  return box;
}

function battleLog(battle) {
  const box = document.createElement("div");
  box.className = "fight-log";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Ход боя";
  box.appendChild(head);
  // Сверху вниз, как в дуэли: лента читается в ту же сторону, в какую
  // шёл бой. Прежде размены шли от нового к старому, а строки внутри
  // размена — в прямом порядке, и лента читалась то вниз, то вверх
  battle.log.forEach((turn) => judgeLines(turn, box));
  return box;
}

// ---------- статистика боёв ----------
//
// Список боёв по дням, а из него — провал в разбор одного боя по ходам.
// Смотреть можно и чужую историю: кнопка «i» в списке клуба ведёт сюда же.

let statsData = null;
let statsWho = null; // null — своя история

// ---------- поиск бойца для статистики ----------
//
// Чужую статистику смотрят по нику, и искать его по рейтингу нельзя: в
// рейтинге верхние полсотни, а спрашивают чаще про того, с кем только
// что дрались. Поэтому поле, а не список.
//
// Ищет сервер: прозвищ в клубе столько же, сколько бойцов, и тянуть их
// все на страницу ради подсказки — это картотека вместо поиска.

let seekTimer = null;
let seekAsked = "";

/** Отложенный поиск: пока набирают, на каждую букву не ходим. */
function seekPlayers(typed) {
  if (seekTimer) clearTimeout(seekTimer);
  const wanted = (typed || "").trim();
  if (wanted.length < 2) {
    showFound(null);
    return;
  }
  seekTimer = setTimeout(() => askPlayers(wanted), 250);
}

async function askPlayers(wanted) {
  seekAsked = wanted;
  try {
    const response = await fetch(
      "api/players?q=" + encodeURIComponent(wanted),
      { headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" } }
    );
    if (!response.ok) throw new Error("Поиск не отвечает.");
    const data = await response.json();
    // Ответ на старый запрос не рисуем: пока он ехал, набрали ещё
    if (seekAsked !== wanted) return;
    showFound(data.fighters || []);
  } catch (error) {
    showFound([], error.message);
  }
}

function showFound(fighters, oops) {
  const box = el("stats-found");
  box.textContent = "";
  if (fighters === null) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  if (oops || !fighters.length) {
    const said = document.createElement("p");
    said.className = "seek-empty";
    said.textContent = oops || "Никого с таким ником не нашлось.";
    box.appendChild(said);
    return;
  }
  fighters.forEach((one) => {
    const row = fighterRow(one);
    // В найденном строка — кнопка: нажал и смотришь его бои
    row.classList.add("seek-row");
    row.addEventListener("click", (event) => {
      // Значок ℹ️ внутри строки ведёт в карточку и остаётся собой
      if (event.target.closest(".fighter-info")) return;
      el("stats-seek").value = "";
      showFound(null);
      loadHistory(one.is_self ? null : one.user_id);
    });
    box.appendChild(row);
  });
}

async function loadHistory(userId) {
  statsWho = userId || null;
  el("stats-note").textContent = "Открываем...";
  try {
    const query = statsWho ? "?user_id=" + statsWho : "";
    const response = await fetch("api/history" + query, {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "Историю не открыть.");
    renderHistory(body);
  } catch (error) {
    el("stats-note").textContent = error.message;
    el("stats-body").textContent = "";
  }
}

function renderHistory(data) {
  statsData = data;
  const counts = data.counts;
  const people = counts.win + counts.loss + counts.draw;
  const raids = data.raids || { wins: 0, total: 0 };
  // Рейды считаем отдельной припиской: в списке они идут вперемешку с
  // дуэлями, но складывать победу над боссом с победой над человеком
  // нельзя — счёт от этого врёт в обе стороны
  const tail = raids.total
    ? " · рейды " + raids.wins + " / " + raids.total
    : "";
  el("stats-note").textContent = data.total
    ? data.name + ": " + people + " " +
      plural(people, "бой", "боя", "боёв") + " — " +
      counts.win + " побед, " + counts.loss + " поражений, " +
      counts.draw + " ничьих" + tail
    : data.name + " ещё не дрался.";

  // «Моя статистика» стоит у поля поиска, а не в списке боёв: вернуться
  // к себе хотят до того, как долистают чужие бои до конца
  el("stats-mine").classList.toggle("hidden", !statsWho);

  renderStatsSum(data, people, raids);

  const body = el("stats-body");
  body.textContent = "";
  data.days.forEach((day) => {
    const head = document.createElement("h2");
    head.className = "shelf-head";
    head.textContent = prettyDay(day.date);
    body.appendChild(head);
    day.fights.forEach((fight) => body.appendChild(fightRow(fight)));
  });
}

/** Плитка сводки: число крупно, подпись под ним. */
function tile(value, label, mark) {
  const box = document.createElement("div");
  box.className = "tile" + (mark ? " tile-" + mark : "");
  const big = document.createElement("span");
  big.className = "tile-value";
  big.textContent = num(value);
  const small = document.createElement("span");
  small.className = "tile-label";
  small.textContent = label;
  box.append(big, small);
  return box;
}

/** Ключевые числа и доли исходов. Только то, что прислал сервер.
 *
 * Полоса здесь одна и показывает ровно то, из чего сложен счёт:
 * победы, поражения, ничьи. Рисовать по трём числам графики за месяц
 * было бы красиво и неправдой — таких данных сервер не присылает.
 */
function renderStatsSum(data, people, raids) {
  const box = el("stats-sum");
  box.textContent = "";
  box.classList.toggle("hidden", !data.total);
  if (!data.total) return;

  const counts = data.counts;
  box.appendChild(tile(people, plural(people, "бой", "боя", "боёв")));
  box.appendChild(tile(counts.win, "побед", "win"));
  box.appendChild(tile(counts.loss, "поражений", "loss"));
  box.appendChild(tile(counts.draw, "ничьих", "draw"));
  // Доли встают ровно под своими числами: в ряду всегда три плитки,
  // и четвёртая с пятой ложатся во второй столбец и в третий — под
  // «побед» и «поражений». Считаем от боёв с людьми: рейды в счёт
  // побед и поражений не идут
  if (people) {
    box.appendChild(shareTile(counts.win, people, "% побед", "win"));
    box.appendChild(shareTile(counts.loss, people, "% поражений", "loss"));
  }
  // Рейды — отдельной плиткой и только если они были: ноль из нуля
  // ничего не говорит, а место занимает
  if (raids.total) {
    box.appendChild(
      tile(raids.wins, "рейдов из " + num(raids.total), "raid")
    );
  }

}

/** Плитка доли: то же, что и обычная, но число в процентах.
 *
 * Проценты целые. Десятая доля процента в счёте из полутора десятков
 * боёв — это не точность, а шум: она меняется от каждого боя и читать
 * её всё равно никто не будет.
 */
function shareTile(value, total, label, mark) {
  const box = tile(0, label, mark);
  box.querySelector(".tile-value").textContent =
    Math.round((value / total) * 100) + "%";
  return box;
}

function prettyDay(date) {
  // «2026-09-03» → «3 сентября»: год в списке за сегодня только мешает
  const months = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
  ];
  const parts = (date || "").split("-");
  if (parts.length !== 3) return date || "";
  const month = months[Number(parts[1]) - 1];
  return month ? Number(parts[2]) + " " + month : date;
}

function fightRow(fight) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = "fight-row " + fight.result;
  const line = document.createElement("span");
  line.className = "fight-row-line";
  line.textContent = fight.emoji + " " + fight.caption;
  const note = document.createElement("span");
  note.className = "fight-row-note";
  const raid = fight.kind === "raid";
  note.textContent = raid
    ? fight.boss_emoji + " " + fight.boss + ", " + fight.boss_level +
      " ур. · волн " + fight.waves + " · урона " + fight.damage
    : fight.mode.emoji + " " + fight.mode.title + ", раундов " + fight.rounds;
  row.appendChild(line);
  row.appendChild(note);
  // У рейда разбора по ходам нет: показываем, чем он кончился и что унесли
  row.addEventListener("click", () =>
    raid ? renderRaidRow(fight) : openFightLog(fight.id)
  );
  return row;
}

/** Заголовок открытого боя со стрелкой назад.
 *
 * Стрелка стоит в самой строке заголовка, а не отдельной широкой
 * кнопкой над ней: кнопка во всю ширину занимала первый экран и
 * кричала громче того, ради чего в бой и заходят, — его разбора.
 * Стрелка без подписи, поэтому имя ей задано словами: диктору
 * «стрелка влево» не говорит ничего.
 */
function fightHead(caption) {
  const head = document.createElement("p");
  head.className = "fight-line fight-head";

  const back = document.createElement("button");
  back.type = "button";
  back.className = "fight-back";
  back.textContent = "←";
  back.title = "К списку боёв";
  back.setAttribute("aria-label", "К списку боёв");
  back.addEventListener("click", () => renderHistory(statsData));

  const said = document.createElement("span");
  said.className = "fight-head-text";
  said.textContent = caption;

  head.append(back, said);
  return head;
}

function renderRaidRow(fight) {
  const body = el("stats-body");
  body.textContent = "";

  body.appendChild(fightHead(fight.emoji + " " + fight.caption));

  const rows = document.createElement("div");
  rows.className = "boss-rows";
  const add = (label, value) => {
    const row = document.createElement("p");
    row.className = "boss-row";
    const name = document.createElement("span");
    name.textContent = label;
    const val = document.createElement("b");
    val.textContent = value;
    row.appendChild(name);
    row.appendChild(val);
    rows.appendChild(row);
  };
  add("Чем кончилось", fight.verdict);
  add("Босс", fight.boss + ", " + fight.boss_level + " ур.");
  add("Волн", String(fight.waves));
  add("Нанесено урона", String(fight.damage));
  add("Вышел из подвала", fight.alive ? "да" : "нет");
  if (fight.allies) add("Ходили вместе", fight.allies);
  if (fight.prize) add("Приз", fight.prize);
  body.appendChild(rows);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = "Разбор по ходам в рейде не ведётся — только итог.";
  body.appendChild(note);
}

async function openFightLog(fightId) {
  try {
    const response = await fetch("api/fight/" + fightId, {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "Бой не открылся.");
    renderFightLog(body);
  } catch (error) {
    popup("Бой", error.message);
  }
}

function renderFightLog(data) {
  const body = el("stats-body");
  body.textContent = "";

  body.appendChild(fightHead(
    data.fight.emoji + " " + data.fight.caption + ", " + data.fight.mode.title
  ));

  if (!data.has_log) {
    const empty = document.createElement("p");
    empty.className = "screen-note";
    empty.textContent = "Этот бой шёл до того, как клуб начал вести разбор.";
    body.appendChild(empty);
    return;
  }
  body.appendChild(turnList(data.turns));
}

function turnList(turns) {
  // Разбор старого боя — теми же словами, какими судья говорил тогда
  const box = document.createElement("div");
  box.className = "fight-log";
  turns.forEach((turn) => judgeLines(turn, box));
  return box;
}

function renderClub(data) {
  clubData = data;
  clubSort = data.sort || clubSort;
  clubLevel = data.level || 0;
  renderClubOrder();
  renderClubLevels(data.levels);
  el("club-count").textContent = data.total
    ? data.total + " " + plural(data.total, "боец", "бойца", "бойцов")
    : "";
  el("club-note").textContent = clubNote(data);

  const list = el("club-list");
  list.textContent = "";
  // В списке игроков вход в карточку — значок, а не вся строка: строка
  // тут длиннее рейтинговой, уровень стоит вплотную к нику, и нажатие
  // на неё целиком пришлось бы делить с чтением
  data.fighters.forEach((fighter) => {
    const row = fighterRow(fighter);
    row.classList.add("club-row");
    list.appendChild(row);
  });
  pagerOf("club", data);
}

/** Чем подписан список — зависит от порядка и отбора.
 *
 * Пустой отбор отличается от пустого клуба словами: «никого такого
 * нет» и «в клубе пока никого» — разные новости, и вторая сбивала бы
 * с толку того, кто просто выбрал уровень, на котором никого нет.
 */
function clubNote(data) {
  if (!data.total) {
    return data.level
      ? "На этом уровне бойцов нет. Выбери другой или сними отбор."
      : "В клубе пока никого.";
  }
  if (data.sort === "name" || data.level) {
    // Мест в таком списке нет нарочно, и об этом стоит сказать: иначе
    // их исчезновение читается как поломка
    return "Список без мест: место даёт рейтинг ELO по всему клубу. "
      + "Значок ℹ️ открывает карточку бойца.";
  }
  return "Места по рейтингу ELO, уровень на них не влияет. "
    + "Значок ℹ️ открывает карточку бойца.";
}

function plural(count, one, few, many) {
  const tail = count % 100;
  if (tail >= 11 && tail <= 14) return many;
  const last = count % 10;
  if (last === 1) return one;
  if (last >= 2 && last <= 4) return few;
  return many;
}

// Какую страницу списка показываем. Номер, а не смещение: смещение
// считает сервер — он же держит и размер страницы
let clubPage = 1;
// Порядок и отбор. Держим здесь, а не читаем из вёрстки: по ним
// собирается запрос, и список уровней приезжает ответом на него же
let clubSort = "rating";
let clubLevel = 0;

/** Переключатели порядка над списком: по ELO или по алфавиту. */
function renderClubOrder() {
  const box = el("club-order");
  box.textContent = "";
  [
    ["rating", "По рейтингу"],
    ["name", "По алфавиту"],
  ].forEach(([code, label]) => {
    box.appendChild(
      chip(label, clubSort === code, () => {
        if (clubSort === code) return;
        clubSort = code;
        loadClub(1);
      })
    );
  });
}

/** Список уровней в отборе — только те, на которых кто-то есть. */
function renderClubLevels(levels) {
  const pick = el("club-level");
  const was = String(clubLevel);
  pick.textContent = "";
  const any = document.createElement("option");
  any.value = "0";
  any.textContent = "любой";
  pick.appendChild(any);
  (levels || []).forEach((level) => {
    const one = document.createElement("option");
    one.value = String(level);
    one.textContent = String(level);
    pick.appendChild(one);
  });
  pick.value = was;
}

async function loadClub(page) {
  clubPage = Math.max(1, page || clubPage);
  const query =
    "api/club?page=" + clubPage
    + "&sort=" + clubSort
    + (clubLevel ? "&level=" + clubLevel : "");
  try {
    const response = await fetch(query, {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Список не открылся.");
    const data = await response.json();
    // Страницу называет ответ, а не запрос: попросили двадцатую, а их
    // три — сервер отдаст третью, и листать дальше надо от неё
    clubPage = data.page || clubPage;
    renderClub(data);
  } catch (error) {
    el("club-note").textContent = error.message;
  }
}

// ---------- рейтинг недели ----------

// Что приехало последним. Нужно, чтобы отличить «ещё не загружали» от
// «загрузили и там пусто»: второе подписывается словами, а первое нет
let ladderData = null;
let ladderPage = 1;

async function loadLadder(page) {
  ladderPage = Math.max(1, page || ladderPage);
  try {
    const response = await fetch("api/ladder?page=" + ladderPage, {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Рейтинг недели не открылся.");
    const data = await response.json();
    ladderPage = data.page || ladderPage;
    renderLadder(data);
  } catch (error) {
    sayLadderOops(error.message);
  }
}

/** Оборванная загрузка: своя записка и кнопка «ещё раз».
 *
 * Пустой рейтинг и не открывшийся рейтинг выглядят одинаково, если не
 * сказать словами, что случилось: в первом случае жать нечего, во
 * втором — только и остаётся. Поэтому список прячем целиком, а не
 * оставляем пустым.
 */
function sayLadderOops(said) {
  el("ladder-oops").classList.remove("hidden");
  el("ladder-oops-note").textContent = said;
  el("ladder-note").textContent = "";
  el("ladder-list").textContent = "";
  el("ladder-pager").classList.add("hidden");
  el("ladder-mine").classList.add("hidden");
  el("ladder-prizes").classList.add("hidden");
}

function renderLadder(data) {
  // Своё место в рейтинге недели знает и строка рейтинга в карточке:
  // спрашивать его вторым запросом, когда ответ уже в руках, незачем
  if (data && data.mine) {
    weekPlace = data.mine.place || 0;
    paintRating();
  }
  ladderData = data;
  el("ladder-oops").classList.add("hidden");
  el("ladder-prizes").classList.remove("hidden");
  el("ladder-window").textContent = "Неделя " + data.window;
  // Подпись о предварительности приезжает с сервера: это часть правил,
  // а не оформления. Закрытая неделя её не носит — её итог уже итог
  el("ladder-note").textContent = data.fighters.length
    ? (data.settled ? "" : data.note)
    : data.empty;

  renderLadderMine(data);
  renderLadderPaid(data.last);
  renderLadderPrizes(data.prizes);

  const list = el("ladder-list");
  list.textContent = "";
  data.fighters.forEach((one) => list.appendChild(ladderRow(one)));
  pagerOf("ladder", data);
}

/** Своя строка над списком: место и награда или прогресс до порога. */
function renderLadderMine(data) {
  const box = el("ladder-mine");
  const mine = data.mine || {};
  box.textContent = "";
  box.classList.remove("hidden");
  const said = document.createElement("span");
  if (mine.qualified && mine.place) {
    said.textContent =
      "Ты на " + mine.place + " месте — "
      + num(mine.prize) + " кр. за неделю";
  } else {
    // До квалификации вместо места — прогресс: ноль был бы неправдой,
    // потому что места у непрошедшего нет вовсе
    said.textContent = "Твой зачёт: " + mine.progress;
  }
  box.appendChild(said);
  if (!mine.qualified) {
    const left = document.createElement("span");
    left.className = "ladder-left";
    left.textContent =
      "осталось " + mine.left + " " + plural(mine.left, "бой", "боя", "боёв");
    box.appendChild(left);
  }
}

/** Чем кончилась прошлая неделя: награда приходит сама и молча. */
function renderLadderPaid(last) {
  const box = el("ladder-paid");
  const has = last && last.prize > 0;
  box.classList.toggle("hidden", !has);
  if (!has) return;
  box.textContent =
    "За прошлую неделю: " + last.place + " место, "
    + num(last.prize) + " кр. уже в кармане";
}

/** Призовая таблица — та же, по которой платят: её считает сервер. */
function renderLadderPrizes(prizes) {
  const box = el("ladder-table");
  box.textContent = "";
  const list = document.createElement("ul");
  list.className = "rows";
  (prizes || []).forEach((one) => {
    list.appendChild(row(one.place + " место", num(one.prize) + " кр."));
  });
  box.appendChild(list);
}

/** Медаль призёра вместо номера места.
 *
 * Медаль встаёт НА место цифры, а не рядом с ней: колонка места одна
 * на весь список, и значок сбоку развалил бы столбец имён ровно на
 * тройке, которую смотрят первой.
 *
 * Цифра остаётся запасным вариантом и исчезает только тогда, когда
 * картинка действительно загрузилась: не доехала — в строке обычный
 * номер, и ни строка, ни переход в карточку от этого не страдают.
 * Имени у медали нет (`alt=""`): место уже сказано рамкой и порядком
 * строк, и диктор, читающий «первое место» дважды, помогает меньше,
 * чем кажется.
 */
function dressRank(place, number) {
  if (!place || !CLUB_ART[number] || !document.body.dataset.ui) return;
  const pic = new Image();
  pic.addEventListener("load", () => {
    pic.className = "rank-pic";
    pic.alt = "";
    place.textContent = "";
    place.classList.add("has-rank");
    place.appendChild(pic);
  });
  pic.src = clubArt(CLUB_ART[number]);
}

/* ---------- начинка коробок ----------

   Коробки стоят в двух местах: на экране бойца они лежат в разметке и
   зовутся по именам, а во всплывашке из списка клуба их строит код.
   Начинка у них одна и та же, и живёт она здесь — иначе одно и то же
   число пришлось бы потом чинить дважды. */

/** Характеристики: четыре строки с прибавками и травмами. */
function fillStats(box, card) {
  box.textContent = "";
  card.stats.forEach((stat) => {
    box.appendChild(heroLine(stat.title, statValue(stat)));
  });
}

/** Бои: победы, поражения, ничьи и рейды. */
function fillRecord(box, card) {
  box.textContent = "";
  box.appendChild(heroLine("Победы", num(card.record.wins), "win"));
  box.appendChild(heroLine("Поражения", num(card.record.losses), "loss-count"));
  box.appendChild(heroLine("Ничьи", num(card.record.draws), "draw"));
  box.appendChild(heroLine("Рейды", raidScore(card.record), "raid"));
}

/** Атака: свой урон и то, что добавляет оружие.
 *
 * В строке урона — только своё: то, что боец выбивает руками. Оружие
 * стоит отдельными строками, по строке на руку, и там уже реальный
 * урон — тот, что долетит до соперника в руках этого класса.
 */
function fillAttack(box, card) {
  const c = card.combat;
  box.textContent = "";
  box.appendChild(heroLine("Урон", c.damage_min + "–" + c.damage_max));
  if (!c.weapon_damage.length) {
    // Безоружному так и пишем. Пустая строка на этом месте читалась бы
    // как «ещё не посчитали», а не как «оружия нет»
    box.appendChild(heroLine("Оружие", "нет", "none"));
  } else {
    c.weapon_damage.forEach((weapon, number) => {
      box.appendChild(
        heroLine(
          number ? "Оружие " + (number + 1) : "Оружие",
          weapon.min + "–" + weapon.max
        )
      );
    });
  }
}

/** Защита: все пять зон и всегда.
 *
 * Ноль в пустой зоне — это ответ на вопрос «чем я закрыт», а
 * пропущенная строка ответа не даёт.
 */
function fillGuard(box, card) {
  box.textContent = "";
  card.armor.forEach((zone) => {
    box.appendChild(
      zone.max > 0
        ? heroLine(zone.title, zone.min + "–" + zone.max)
        : heroLine(zone.title, "0", "zero")
    );
  });
}

/** Модификаторы: два столбца процентов. */
function fillMods(left, right, c) {
  left.textContent = "";
  left.appendChild(
    share(c, "crit_chance", "Крит", c.crit_chance + "% ×" + c.crit_power, true)
  );
  left.appendChild(share(c, "anticrit", "Антикрит", null, true));
  left.appendChild(share(c, "dodge_chance", "Уворот", null, true));
  left.appendChild(share(c, "accuracy", "Точность", null, true));

  right.textContent = "";
  right.appendChild(share(c, "counter_chance", "Контрудар", null, true));
  // Насколько крепко держится блок, когда в него упирается крит: то,
  // что не удержалось, проходит половиной максимального урона
  right.appendChild(share(c, "block_hold", "Держит блок", null, true));
  right.appendChild(heroLine("Сопротивление", c.resist + "%"));
  right.appendChild(heroLine("Пробитие", c.penetration + "%"));
}

/** Место и день рождения — одной подписью под всем. */
function fillBorn(line, card) {
  line.textContent = "";
  line.append("Место рождения — ");
  const where = document.createElement("b");
  where.textContent = card.birthplace;
  const when = document.createElement("span");
  when.textContent = card.birthday;
  line.append(where, when);
}

/** Заголовок внутри коробки. */
function heroSub(title, extraClass) {
  const head = document.createElement("div");
  head.className = "hero-sub" + (extraClass ? " " + extraClass : "");
  head.textContent = title;
  return head;
}

/** Коробка с заголовком и начинкой. */
function heroBox(title, fill, extraClass) {
  const box = document.createElement("div");
  box.className = "hero-box" + (extraClass ? " " + extraClass : "");
  box.appendChild(heroSub(title));
  const body = document.createElement("div");
  fill(body);
  box.appendChild(body);
  return box;
}

/** Коробка из двух столбцов с заголовком у каждого. */
function heroPair(first, second) {
  const box = document.createElement("div");
  box.className = "hero-box hero-fight";
  const split = document.createElement("div");
  split.className = "hero-split";
  [first, second].forEach(([title, fill, extraClass]) => {
    const column = document.createElement("div");
    column.appendChild(heroSub(title, extraClass));
    const body = document.createElement("div");
    fill(body);
    column.appendChild(body);
    split.appendChild(column);
  });
  box.appendChild(split);
  return box;
}

/** Строка рейтинга: число во всю ширину, место рядом с ним.
 *
 * Место знает только своя карточка: недельный рейтинг считают один раз
 * за заход и кладут в неё. У чужого бойца остаётся одно число — и это
 * честно: место его в клубе отсюда не видно.
 */
function ratingRow(record) {
  const box = document.createElement("div");
  box.className = "hero-box hero-rating";
  const head = document.createElement("span");
  head.className = "hero-head";
  head.textContent = "Рейтинг";
  const side = document.createElement("span");
  side.className = "hero-rating-side";
  const elo = document.createElement("span");
  elo.className = "hero-elo";
  elo.textContent = num(record.rating);
  side.appendChild(elo);
  if (record.week_place) {
    const said = document.createElement("span");
    said.className = "hero-place";
    said.textContent = record.week_place + " место";
    side.appendChild(said);
  }
  box.append(head, side);

  // Тот же ряд, что на своём экране: отступ снизу живёт у ряда, а не у
  // коробки — на карточке в нём стоит ещё и награда за вход, и отступ
  // у одной из коробок развалил бы ряд. Голой коробкой рейтинг
  // оставался без отступа вовсе, и характеристики липли к нему
  const row = document.createElement("div");
  row.className = "hero-rating-row";
  row.appendChild(box);
  return row;
}

/** Все коробки бойца разом: характеристики, бои, атака, защита, модификаторы.
 *
 * Строит их код, а не разметка, и имён узлам не даёт: одно имя на две
 * копии одного блока сделало бы вторую невидимой для всего остального.
 */
function heroBoxes(card) {
  const out = document.createDocumentFragment();

  const duo = document.createElement("div");
  duo.className = "hero-duo";
  duo.append(
    heroBox("Характеристики", (body) => fillStats(body, card)),
    heroBox("Бои", (body) => fillRecord(body, card))
  );
  out.appendChild(duo);

  out.appendChild(
    heroPair(
      ["Атака", (body) => fillAttack(body, card)],
      ["Защита", (body) => fillGuard(body, card), "guard"]
    )
  );

  const mods = document.createElement("div");
  mods.className = "hero-box hero-fight";
  mods.appendChild(heroSub("Модификаторы"));
  const split = document.createElement("div");
  split.className = "hero-split";
  const left = document.createElement("div");
  const right = document.createElement("div");
  fillMods(left, right, card.combat);
  split.append(left, right);
  mods.appendChild(split);
  out.appendChild(mods);

  return out;
}

/** Коробки раздела бойца: атака, защита, модификаторы, бои и рождение.
 *
 * Всё это прежде лежало одним списком в сорок строк, и найти нужное
 * число в нём можно было только сверху вниз. Коробка отвечает на один
 * вопрос: чем я бью, чем закрываюсь, что у меня по бою, сколько я
 * выиграл.
 */
function renderHeroSheet(card) {
  fillRecord(el("record"), card);
  fillAttack(el("hero-attack"), card);
  fillGuard(el("hero-guard"), card);
  fillMods(el("hero-mods-left"), el("hero-mods-right"), card.combat);
  paintRating(card);
  fillBorn(el("hero-born"), card);
}

/** Строка рейтинга: число и место в недельном рейтинге рядом с ним.
 *
 * Карточку рисуют после каждого действия, а место живёт в рейтинге
 * недели и приходит отдельным запросом. Поэтому карточку и место
 * храним врозь: пришла новая карточка — число обновилось, место
 * осталось тем же, каким его в последний раз видели.
 */
let heroCard = null;
let weekPlace = null;

function paintRating(card) {
  if (card) {
    heroCard = card;
    // Место приезжает только с самой карточкой, а не с ответом на
    // действие: пришло — запоминаем, не пришло — оставляем то, что
    // знали. Иначе место мигало бы на каждой покупке
    if (typeof card.record.week_place === "number") {
      weekPlace = card.record.week_place;
    }
  }
  if (!heroCard) return;
  const box = el("hero-rating-side");
  if (!box) return;
  box.textContent = "";

  const elo = document.createElement("span");
  elo.className = "hero-elo";
  elo.textContent =
    heroCard.record.rating == null ? "—" : num(heroCard.record.rating);
  box.appendChild(elo);

  const place = weekPlace || 0;
  if (!place) {
    el("hero-rating").classList.remove("prize");
    return;
  }
  // Призовое место — медалью, та же, что в рейтинге недели. Не
  // приехала — остаётся подпись с номером: место сказано в любом
  // случае, картинка только добавляет к нему вес
  const said = document.createElement("span");
  said.className = "hero-place";
  said.textContent = place + " место";
  box.appendChild(said);

  const prize = place >= 1 && place <= 3;
  el("hero-rating").classList.toggle("prize", prize);
  if (!prize) return;
  const pic = new Image();
  pic.addEventListener("load", () => {
    pic.className = "hero-medal";
    pic.alt = "";
    box.replaceChild(pic, said);
  });
  pic.src = clubArt(CLUB_ART[place]);
}

/** Строка рейтинга недели: всё то же плюс бои за неделю и награда. */
function ladderRow(one) {
  const box = fighterRow(one, showFighter);
  box.classList.add("ladder-row");
  // Тройка призёров выделяется металлом, остальные идут ровными
  // строками. Место считает сервер по всему рейтингу, поэтому на
  // второй странице золота не будет — и правильно
  if (one.place >= 1 && one.place <= 3) {
    box.classList.add("ladder-top", "ladder-top-" + one.place);
    dressRank(box.querySelector(".fighter-place"), one.place);
  }
  const fights = document.createElement("span");
  fights.className = "ladder-fights";
  fights.textContent = one.fights + " б.";
  fights.title = "Зачётных боёв за неделю";
  const prize = document.createElement("span");
  prize.className = "ladder-prize" + (one.prize ? "" : " ladder-none");
  prize.textContent = one.prize ? num(one.prize) : "—";
  prize.title = one.prize
    ? "Предварительная награда за это место"
    : "За это место не платят";
  box.append(fights, prize);
  return box;
}

/** Стрелки под списком: «← 1–50 из 137 →». Одна страница — стрелок нет.
 *
 * Один счётчик на оба списка: считается в них одно и то же, и две
 * копии этого счёта однажды разошлись бы.
 */
function pagerOf(name, data) {
  const pager = el(name + "-pager");
  const pages = data.pages || 1;
  pager.classList.toggle("hidden", pages < 2);
  if (pages < 2) return;
  const page = data.page || 1;
  const first = (data.offset || 0) + 1;
  const last = (data.offset || 0) + data.fighters.length;
  el(name + "-where").textContent =
    first + "–" + last + " из " + num(data.total);
  // Крайние страницы гасим, а не прячем: кнопка, исчезающая под
  // пальцем, уводит нажатие на соседнюю
  el(name + "-prev").disabled = page <= 1;
  el(name + "-next").disabled = page >= pages;
}

// ---------- касса ----------

function plusButton() {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "plus";
  btn.textContent = "+";
  btn.title = "Пополнить счёт";
  btn.setAttribute("aria-label", "Пополнить счёт");
  btn.addEventListener("click", (event) => {
    event.stopPropagation();
    showTopUp();
  });
  return btn;
}

function purse(credits) {
  const box = document.createElement("span");
  box.className = "purse";
  const amount = document.createElement("span");
  amount.textContent = num(credits) + " 💰";
  box.append(amount, plusButton());
  return box;
}

function packCard(pack) {
  const box = document.createElement("div");
  box.className = "pack";

  const head = document.createElement("div");
  head.className = "pack-head";
  const title = document.createElement("span");
  title.className = "pack-title";
  title.textContent = pack.emoji + " " + pack.title;
  head.appendChild(title);
  if (pack.profit > 0) {
    const badge = document.createElement("span");
    badge.className = "pack-profit";
    badge.textContent = "выгоднее на " + pack.profit + "%";
    head.appendChild(badge);
  }

  const amount = document.createElement("div");
  amount.className = "pack-amount";
  amount.textContent = num(pack.total) + " 💰";
  if (pack.bonus) {
    const bonus = document.createElement("span");
    bonus.className = "pack-bonus";
    bonus.textContent = " " + num(pack.credits) + " + " + num(pack.bonus) + " сверху";
    amount.appendChild(bonus);
  }

  box.append(head, amount);
  if (pack.note) {
    const note = document.createElement("div");
    note.className = "pack-note";
    note.textContent = pack.note;
    box.appendChild(note);
  }
  box.appendChild(
    button(pack.stars + " ⭐ — купить", { onClick: () => buyPack(pack) })
  );
  return box;
}

function renderTopUp(data) {
  el("topup-purse").textContent = "";
  el("topup-purse").appendChild(document.createTextNode(num(data.credits) + " 💰"));
  el("topup-note").textContent = data.open
    ? "Кредиты падают на счёт сразу после оплаты."
    : "Касса закрыта: оплату принимает бот командой /topup.";

  const list = el("topup-list");
  list.textContent = "";
  data.packs.forEach((pack) => list.appendChild(packCard(pack)));
}

async function loadTopUp() {
  try {
    const response = await fetch("api/topup", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Касса не открылась.");
    renderTopUp(await response.json());
  } catch (error) {
    el("topup-note").textContent = error.message;
  }
}

async function buyPack(pack) {
  if (busy) return;
  if (!tg || !tg.openInvoice) {
    popup("Касса", "Открой кассу в самом боте: команда /topup.");
    return;
  }
  busy = true;
  try {
    const data = await post("api/invoice", { code: pack.code });
    tg.openInvoice(data.link, async (status) => {
      if (status === "paid") {
        haptic((feedback) => feedback.notificationOccurred("success"));
        shopData = null;  // кредитов стало больше
        await refresh();
        await loadTopUp();
        popup(
          "✅ " + pack.emoji + " " + pack.title,
          "На счёт упало " + num(pack.total) + " 💰. За вещами — в лавку."
        );
      } else if (status === "failed") {
        popup("Не прошло", "Оплата не прошла. Звёзды остались у тебя.");
      }
    });
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

async function refresh() {
  try {
    const response = await fetch("api/card", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (response.ok) render(await response.json(), true);
  } catch (error) {
    console.error("card refresh failed", error);
  }
}

// ---------- карточка не отстаёт от боя ----------
//
// Уровень берут в бою — в ветке группы или на ринге, — а карточка грузится
// один раз за сеанс. Поэтому перечитываем её сами: когда вернулись в
// приложение, когда открыли «Персонажа» или рюкзак, и понемногу, пока
// приложение открыто. Иначе новый уровень и свободные очки видно только
// после того, как мини-апп закроют и откроют заново.
const CARD_HEARTBEAT = 20000;

function cardIsBusy() {
  // Человек раскладывает очки — перечитать карточку значит стереть то,
  // что он уже нащёлкал. Дождёмся, пока применит или откажется.
  return draftTotal() > 0;
}

async function catchUp() {
  if (document.hidden || cardIsBusy()) return;
  await refresh();
  // Здоровье затягивается само, и прайс больницы с ним стареет: пока
  // боец читает, ему уже нужно долить меньше. Полоса тикает сама, а
  // числа в прайсе приходят с сервера — обновляем их тем же ударом
  if (lastTab === "hospital") await loadHospital();
}

async function loadShop() {
  try {
    const response = await fetch("api/shop", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Лавка закрыта.");
    renderShop(await response.json());
  } catch (error) {
    el("shop-note").textContent = error.message;
  }
}

async function purchase(item) {
  if (busy) return;
  const ok = await askConfirm(
    "🛍 Покупка",
    "Вы приобретаете предмет " + item.title + " за " + item.price + " кредитов"
  );
  if (!ok) return;
  if (busy) return;
  busy = true;
  try {
    const data = await post("api/buy", { code: item.code });
    render(data.card, true);
    renderShop(data.shop);
    haptic((feedback) => feedback.notificationOccurred("success"));
    popup("🛍 " + data.bought.title, boughtNote(data.bought));
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

async function handIn(item) {
  if (busy) return;
  const ok = await askConfirm(
    "🏪 Сдать в лавку",
    "Вы сдаете " + item.title + " в Лавку клуба и получите за это " +
      item.buyback + " кредитов"
  );
  if (!ok) return;
  busy = true;
  try {
    const data = await post("api/handin", { item_id: item.id });
    render(data.card, true);
    renderShop(data.shop);
    haptic((feedback) => feedback.notificationOccurred("success"));
    popup(
      "🏪 " + data.handin.title,
      "Сдано в лавку за " + data.handin.paid + " 💰. На счету " +
        data.handin.credits + " 💰."
    );
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

function boughtNote(bought) {
  const paid = "Куплено за " + bought.price + " 💰. ";
  if (bought.consumable) {
    return paid + "Склянка ждёт в инвентаре — там же её и выпить.";
  }
  return bought.can_equip
    ? paid + "Вещь ждёт в инвентаре — надеть можно на вкладке «Боец»."
    : paid + "Надеть пока нечем: требования не выполнены — вещь полежит "
      + "в инвентаре.";
}

function runningBoost() {
  // Временный эликсир на бойце один: возвращаем его, если он есть
  return effects.find((effect) => effect.boost) || null;
}

async function usePotion(potion) {
  if (busy) return;

  // Другой временный вытеснит нынешний, и человек должен узнать об этом
  // до глотка, а не после: склянка тратится в любом случае.
  const running = potion.boost ? runningBoost() : null;
  if (running && running.code !== potion.code) {
    const ok = await confirmAction(
      "Сейчас действует «" + running.title + "»."
        + "\nЕсли выпьешь «" + potion.title + "», прежний эффект закончится."
        + "\nПродолжить?"
    );
    if (!ok) return;
  }

  busy = true;
  try {
    const data = await post("api/use", { code: potion.code });
    render(data.card, true);
    shopData = null;  // «уже есть» на витрине изменилось
    haptic((feedback) => feedback.notificationOccurred("success"));
    const used = data.used;
    const left = used.left
      ? "\nОсталось таких: " + used.left + " шт."
      : "\nЭто была последняя.";
    const gone = (used.replaced || []).length
      ? "\nЗакончилось действие: " + used.replaced.join(", ") + "."
      : "";
    popup(
      potion.icon + " " + used.title,
      (used.healed
        ? "Здоровья прибавилось на " + used.healed + "."
        : (used.extended ? "Эффект продлён — держится " : "Эффект пошёл — держится ")
          + spell(used.seconds_left) + ".") + gone + left
    );
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// ---------- действия ----------

let busy = false;
let shopData = null;

/** Сказать серверу, что боец открыл карточку из каталога.
 *
 * Одно из заданий бармена ровно в том и состоит — прочитать условия, а
 * не просто войти в дом. Карточку рисует страница из уже приехавшего
 * каталога, поэтому сама она сказать об этом иначе не может.
 *
 * Отказ глотаем молча: это не действие игрока, а примечание на полях.
 * Карточка открылась, и ронять её из-за отметки в журнале заданий
 * было бы хуже всего.
 */
async function sawCard(catalog, code) {
  try {
    await post("api/seen", { catalog: catalog, code: code });
  } catch (error) {
    /* отметка не поставилась — экран от этого не страдает */
  }
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Telegram-Init-Data": (tg && tg.initData) || "",
    },
    body: JSON.stringify(body || {}),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Судья не разрешил.");
  return data;
}

async function act(url, body) {
  if (busy) return;
  busy = true;
  try {
    const card = await post(url, body);
    render(card, true);
    shopData = null;  // «уже есть» на витрине могло измениться
    haptic((feedback) => feedback.impactOccurred("light"));
    // Вещи держатся друг за друга: сняли меч — ушёл и нож, который стоял
    // на его прибавке. Молчать об этом нельзя, слот пустеет сам собой.
    if (card.undressed && card.undressed.length) {
      popup(
        "👕 Слетело с бойца",
        "Требования больше не выполнены, ушло в рюкзак:\n"
          + card.undressed.join("\n")
      );
    }
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// ---------- мастерская ----------
//
// Три вкладки одной локации: починка, прилавок модификаторов и мастер.
// Мастер — два слота: вещь и модификатор. Пока в слотах не оба, кнопка
// молчит; при нажатии слоты сходятся, вспыхивает модификация, и на вещи
// остаётся звёздочка своей ступени.

let workshopData = null;
let workshopTab = "repair";
let masterPick = { item: null, mod: null };

const WORKSHOP_TABS = [
  ["repair", "🔧 Ремонт"],
  ["shop", "🛒 Модификаторы"],
  ["master", "✨ Мастер"],
];

// ---------- больница ----------
//
// Здоровье затягивается само, и это бесплатно: десять минут с нуля до
// полного. Больница продаёт не здоровье, а время — тому, кого только
// что избили, до ринга ещё восемь минут, и он либо ждёт, либо платит.
//
// Поэтому на экране сначала полоса здоровья, а уже под ней прайс. И
// цена стоит на кнопке всегда, даже когда кредитов не хватает: «у вас
// недостаточно» вместо цены не говорит, сколько нужно накопить.
let hospitalData = null;

async function loadHospital() {
  try {
    const response = await fetch("api/hospital", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Приём закончен.");
    renderHospital(await response.json());
  } catch (error) {
    popup("Больница", error.message);
  }
}

function renderHospital(data) {
  hospitalData = data;
  el("shop-purse-hospital").textContent = "";
  el("shop-purse-hospital").appendChild(purse(data.credits));

  const whole = data.hp.missing <= 0 && !(data.injury && data.injury.code);
  el("hospital-note").textContent = whole
    ? "Врач осматривает тебя и разводит руками: лечить нечего."
    : "Здоровье затягивается и само — больница просто не даёт ждать.";

  const list = el("hospital-list");
  list.textContent = "";
  list.appendChild(walletBar(data.purse, loadHospital));
  // Травма лечится отдельно от здоровья: другая беда, другая цена — и
  // стоит она первой, потому что с ней в клуб не пускают вовсе
  if (data.injury && data.injury.code) list.appendChild(injuryCure(data.injury));
  // Дешёвое лечение, которого хватает целиком, делает дорогое бессмысленным
  const enough = data.cures.filter((cure) => cure.healed >= data.hp.missing);
  const cheapest = enough.length
    ? Math.min(...enough.map((cure) => cure.price))
    : 0;
  data.cures.forEach((cure) => list.appendChild(cureCard(cure, cheapest)));
}

function injuryCure(hurt) {
  const box = document.createElement("div");
  box.className = "cure hurt";

  const title = document.createElement("div");
  title.className = "cure-title";
  title.textContent = "🤕 " + hurt.title;
  box.appendChild(title);

  const note = document.createElement("div");
  note.className = "cure-note";
  note.textContent = hurt.text;
  box.appendChild(note);

  const gain = document.createElement("div");
  gain.className = "cure-gain";
  gain.textContent = hurt.crippled
    ? "После лечения — " + hurt.cure_minutes + " мин, и снова на ринг"
    : "После лечения — " + hurt.cure_minutes + " мин, и как новый";
  box.appendChild(gain);

  // По полису лечение дешевле впятеро, и сказать об этом надо здесь:
  // одно дешёвое число выглядело бы просто дешёвым лечением, а не
  // работой документа, за который заплачено
  if (hurt.insured) {
    const saved = document.createElement("div");
    saved.className = "cure-insured";
    saved.textContent =
      "📄 По полису: −" + hurt.discount + "%, вместо " + num(hurt.full_price)
      + " 💰. Экономия " + num(hurt.saved) + " 💰.";
    box.appendChild(saved);
  }

  box.appendChild(
    button("Лечить · " + num(hurt.price) + " 💰", {
      disabled: !hurt.affordable,
      onClick: () => takeInjuryCure(hurt),
    })
  );
  return box;
}

async function takeInjuryCure(hurt) {
  if (busy) return;
  busy = true;
  try {
    const data = await post("api/injury", {});
    render(data.card, true);
    renderHospital(data.hospital);
    popup(
      "🤕 " + data.done.title,
      "Вылечили. Отлежаться — ещё " + data.done.minutes + " мин."
    );
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

function cureCard(cure, cheapest) {
  const box = document.createElement("div");
  box.className = "cure";

  const title = document.createElement("div");
  title.className = "cure-title";
  title.textContent = cure.title;
  box.appendChild(title);

  const note = document.createElement("div");
  note.className = "cure-note";
  note.textContent = cure.note;
  box.appendChild(note);

  // Сколько дольют именно этому бойцу: у полного выздоровления число
  // своё на каждый раз, да и сотня перевязки упирается в потолок
  const gain = document.createElement("div");
  gain.className = "cure-gain";
  gain.textContent = cure.useful
    ? "❤️ Дольют " + num(cure.healed)
    : "❤️ Доливать нечего";
  box.appendChild(gain);

  // Переплату называем вслух: за то же самое рядом просят меньше
  if (cure.useful && cheapest && cure.price > cheapest) {
    const cheaper = document.createElement("div");
    cheaper.className = "cure-cheaper";
    cheaper.textContent = "Столько же дольют за " + num(cheapest) + " 💰";
    box.appendChild(cheaper);
  }

  // Цена на кнопке стоит всегда, даже когда её нечем заплатить: «не
  // хватает кредитов» вместо числа не говорит, сколько копить. Почему
  // кнопка серая, видно тут же — по счёту сверху и по строке «дольют»
  box.appendChild(
    button("Лечиться · " + num(cure.price) + " 💰", {
      disabled: !cure.useful || !cure.affordable,
      onClick: () => takeCure(cure),
    })
  );
  return box;
}

async function takeCure(cure) {
  if (busy) return;
  busy = true;
  try {
    const data = await post("api/heal", { cure: cure.code });
    render(data.card, true);
    renderHospital(data.hospital);
    popup(
      "🏥 " + data.done.title,
      "Здоровья прибавилось на " + num(data.done.healed) +
        ". Списано " + num(data.done.price) + " 💰."
    );
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

async function loadWorkshop() {
  try {
    const response = await fetch("api/workshop", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Мастерская закрыта.");
    renderWorkshop(await response.json());
  } catch (error) {
    popup("Мастерская", error.message);
  }
}

function openWorkshop() {
  pickWorkshopTab("repair");
  showTab("workshop");
}

function pickWorkshopTab(name) {
  workshopTab = name;
  WORKSHOP_TABS.forEach(([code]) => {
    el("workshop-" + code).classList.toggle("hidden", code !== name);
  });
  if (workshopData) renderWorkshop(workshopData);
}

function renderWorkshop(data) {
  workshopData = data;
  el("shop-purse-workshop").textContent = "";
  el("shop-purse-workshop").appendChild(purse(data.credits));

  const tabs = el("workshop-tabs");
  tabs.textContent = "";
  WORKSHOP_TABS.forEach(([code, label]) => {
    tabs.appendChild(chip(label, workshopTab === code, () => pickWorkshopTab(code)));
  });

  renderRepairTab(data);
  renderModsTab(data);
  renderMasterTab(data);
}

function renderRepairTab(data) {
  el("repair-note").textContent = data.repair.length
    ? "Чинят только снятое: сначала снимите вещь в инвентаре, потом несите сюда."
    : "Чинить нечего: всё снятое целое, а надетое сюда не берут.";
  const list = el("repair-list");
  list.textContent = "";
  list.appendChild(walletBar(data.purse, loadWorkshop));
  // На вкладке лежит только побитое, и делают тут одно — чинят. Поэтому
  // на карточке одна кнопка: не хватает на всю починку — чиним на сколько
  // хватает, и это написано прямо на ней
  // Считаем по тому кошельку, которым здесь платят: у бойца с картой
  // деньги лежат на счету, и наличные о них ничего не знают
  const money = spendable(data);
  data.repair.forEach((item) => {
    const card = thingCard(item, money, false, true);
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    const affordable = Math.min(item.wear, money);
    const full = item.repair_price <= money;
    buttons.appendChild(
      button(
        full
          ? "Чинить · " + item.repair_price + " 💰"
          : affordable > 0
            ? "Чинить на " + affordable + " 💰"
            : "Чинить · " + item.repair_price + " 💰",
        {
          secondary: true,
          disabled: affordable <= 0,
          onClick: () => repair(item, full ? null : affordable),
        }
      )
    );
    card.querySelector(".thing-body").appendChild(buttons);
    list.appendChild(card);
  });
}

function modCard(mod, buyable) {
  const box = document.createElement("div");
  box.className = "mod lvl" + mod.level;

  // Картинка модификатора. Точки ступени здесь нет намеренно: она
  // принадлежит вещи, а не заточке. Ступень на прилавке видно по
  // названию, полосе и цветной кромке карточки
  const pic = document.createElement("div");
  pic.className = "mod-pic";
  pic.appendChild(slotPicture(mod, mod.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "mod-body";

  const title = document.createElement("div");
  title.className = "mod-title";
  title.textContent = mod.icon + " " + mod.title;
  body.appendChild(title);

  const gain = document.createElement("div");
  gain.className = "mod-gain";
  gain.textContent = mod.gain;
  body.appendChild(gain);

  if (mod.owned) {
    const have = document.createElement("div");
    have.className = "mod-have";
    have.textContent = "🎒 В рюкзаке: " + mod.owned + " шт.";
    body.appendChild(have);
  }

  if (buyable) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    // Цена стоит на кнопке всегда, даже когда денег не хватает: на
    // прилавке смотрят, сколько это стоит, а не сколько у тебя в
    // кошельке. Что кредитов мало, видно по серой кнопке — и по счёту
    // в шапке, который стоит рядом
    buttons.appendChild(
      button("Купить · " + mod.price + " 💰", {
        disabled: !mod.can_afford,
        onClick: () => buyMod(mod),
      })
    );
    body.appendChild(buttons);
  }
  box.appendChild(body);
  return box;
}

function renderModsTab(data) {
  el("mods-note").textContent =
    "Заточка добавляет оружию урон, щиту броню, модификатор — одну "
    + "характеристику. Сколько именно, решает бросок у мастера.";
  const list = el("mods-list");
  list.textContent = "";
  list.appendChild(walletBar(data.purse, loadWorkshop));
  data.shop.forEach((section) => {
    const head = document.createElement("h2");
    head.className = "shelf-head";
    head.textContent = section.icon + " " + section.title;
    list.appendChild(head);
    const rows = document.createElement("div");
    rows.className = "mod-list";
    section.items.forEach((mod) => rows.appendChild(modCard(mod, true)));
    list.appendChild(rows);
  });
}

// Слот мастера: пустой ждёт выбора, полный показывает, что в него положили
function fillSlot(box, chosen, empty) {
  box.textContent = "";
  box.classList.toggle("full", Boolean(chosen));
  if (!chosen) {
    const hint = document.createElement("span");
    hint.className = "master-empty";
    hint.textContent = empty;
    box.appendChild(hint);
    return;
  }
  const pic = document.createElement("div");
  pic.className = "master-pic";
  pic.appendChild(slotPicture(chosen, chosen.icon || chosen.star));
  box.appendChild(pic);
  const title = document.createElement("span");
  title.className = "master-title";
  title.textContent = chosen.title;
  box.appendChild(title);
}

function renderMasterTab(data) {
  const item = masterPick.item
    ? data.targets.find((row) => row.id === masterPick.item.id)
    : null;
  const mod = masterPick.mod
    ? data.mods.find((row) => row.code === masterPick.mod.code)
    : null;
  masterPick = { item: item || null, mod: mod || null };

  el("master-note").textContent = data.targets.length
    ? "Модифицировать вещь можно один раз — второй звёздочки не будет."
    : "Модифицировать нечего: на всех вещах уже стоят звёздочки.";
  fillSlot(el("master-item"), masterPick.item, "Вещь");
  fillSlot(el("master-mod"), masterPick.mod, "Модификатор");
  el("master-go").disabled = !(masterPick.item && masterPick.mod);
  renderMasterPicker(data);
}

let masterPicking = "";

function renderMasterPicker(data) {
  const box = el("master-picker");
  box.textContent = "";
  if (!masterPicking) return;

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent =
    masterPicking === "item" ? "Что модифицируем" : "Чем модифицируем";
  box.appendChild(head);

  if (masterPicking === "item") {
    // Если модификатор уже выбран, показываем только то, на что он ложится
    const fit = masterPick.mod ? masterPick.mod.kind : null;
    const rows = data.targets.filter((row) => !fit || row.mod_kind === fit);
    if (!rows.length) {
      box.appendChild(emptyLine("Подходящих вещей нет."));
      return;
    }
    const list = document.createElement("div");
    list.className = "bag-list";
    rows.forEach((row) => {
      const card = thingCard(row, data.credits, false, true);
      card.classList.add("pickable");
      card.addEventListener("click", () => {
        masterPick.item = row;
        masterPicking = "";
        renderWorkshop(data);
      });
      list.appendChild(card);
    });
    box.appendChild(list);
    return;
  }

  const fit = masterPick.item ? masterPick.item.mod_kind : null;
  const rows = data.mods.filter((row) => !fit || row.kind === fit);
  if (!rows.length) {
    box.appendChild(
      emptyLine(
        data.mods.length
          ? "Под эту вещь в рюкзаке модификаторов нет."
          : "Модификаторов в рюкзаке нет — их покупают на соседней вкладке."
      )
    );
    return;
  }
  const list = document.createElement("div");
  list.className = "mod-list";
  rows.forEach((row) => {
    const card = modCard(row, false);
    card.classList.add("pickable");
    card.addEventListener("click", () => {
      masterPick.mod = row;
      masterPicking = "";
      renderWorkshop(data);
    });
    list.appendChild(card);
  });
  box.appendChild(list);
}

function emptyLine(text) {
  const line = document.createElement("p");
  line.className = "screen-note";
  line.textContent = text;
  return line;
}

async function buyMod(mod) {
  if (busy) return;
  busy = true;
  try {
    const data = await post("api/mod", { action: "buy", code: mod.code });
    render(data.card, true);
    renderWorkshop(data.workshop);
    popup(mod.title, "Куплено за " + data.done.price + " 💰. Модификатор в рюкзаке.");
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// Вспышка модификации: слоты сходятся, гремит взрыв, и только потом
// показываем, что выпало. Запрос идёт параллельно — ждём оба
function playBurst() {
  const stage = document.querySelector(".master");
  if (!stage) return Promise.resolve();
  stage.classList.add("going");
  return new Promise((done) => {
    setTimeout(() => {
      stage.classList.add("boom");
      setTimeout(() => {
        stage.classList.remove("going", "boom");
        done();
      }, 520);
    }, 420);
  });
}

async function runMaster() {
  if (busy || !(masterPick.item && masterPick.mod)) return;
  busy = true;
  const item = masterPick.item;
  const mod = masterPick.mod;
  try {
    const [data] = await Promise.all([
      post("api/mod", { action: "apply", item_id: item.id, code: mod.code }),
      playBurst(),
    ]);
    masterPick = { item: null, mod: null };
    render(data.card, true);
    renderWorkshop(data.workshop);
    const done = data.done;
    popup(
      done.star + " " + done.title,
      mod.title + ": " + done.gain + ".\nЗвёздочка осталась на вещи навсегда."
    );
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

async function repair(item, points) {
  if (busy) return;
  busy = true;
  try {
    const data = await post("api/repair", { item_id: item.id, points: points });
    render(data.card, true);
    // Список ремонта приходит вместе с ответом: починенная вещь исчезает
    // из него тут же, а не ждёт, пока дверь откроют заново
    if (data.workshop) renderWorkshop(data.workshop);
    shopData = null;  // кредитов стало меньше
    const done = data.repair;
    let text = "Снято износа: " + done.points + ", списано " + done.price + " 💰.";
    if (done.destroyed) {
      text = "Чинить было уже нечего: «" + item.title + "» рассыпалась в труху.";
    } else if (done.degraded) {
      text += "\nЗапас прочности просел на пункт — вещь стареет.";
    }
    popup(item.title, text);
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

// ---------- образ бойца ----------

function closeSheet() {
  el("sheet").classList.add("hidden");
  // Окно одно, и состав семьи — один из его жильцов: закрыли окно —
  // перерисовывать туда больше нечего
  clanSheetOpen = false;
}

// `middle` — показать не листом снизу, а окном посередине экрана. Лист
// хорош для длинного списка: гардероб и чужая карточка листаются, и
// начинать их от нижнего края правильно. Вещь же — это одна карточка и
// две кнопки, и ради них лист уезжал бы на пол-экрана
function openSheet(title, note, middle) {
  el("sheet-title").textContent = title;
  el("sheet-note").textContent = note || "";
  el("sheet-list").textContent = "";
  el("sheet").classList.toggle("middle", Boolean(middle));
  el("sheet").classList.remove("hidden");
}

function lookTile(look, onPick) {
  const box = document.createElement("button");
  box.type = "button";
  box.className =
    "look" + (look.current ? " current" : "") + (look.owned ? "" : " locked");

  const pic = document.createElement("div");
  pic.className = "look-pic";
  if (look.image) {
    const img = document.createElement("img");
    img.src = look.image;
    img.alt = look.title;
    img.loading = "lazy";
    img.decoding = "async";
    img.addEventListener("error", () => {
      img.replaceWith(document.createTextNode(look.emoji));
    });
    pic.appendChild(img);
  } else {
    pic.textContent = look.emoji;
  }

  const title = document.createElement("div");
  title.className = "look-title";
  title.textContent = look.title;

  const tag = document.createElement("div");
  tag.className = "look-tag";
  if (look.current) {
    tag.textContent = "надет";
    tag.classList.add("on");
  } else if (look.owned) {
    tag.textContent = look.price ? "куплен" : "доступен";
  } else {
    tag.textContent = num(look.price) + " 💰";
    if (!look.affordable) tag.classList.add("poor");
  }

  box.append(pic, title, tag);
  // Нажатие приходит снаружи: в карточке плитка надевает образ, на полке
  // дома — покупает. Плитка от этого не меняется, и рисовать её дважды
  // было бы незачем
  box.addEventListener("click", () => (onPick || pickLook)(look));
  return box;
}

// Гардероб приходит уже своего пола: делить его на «мужские» и «женские»
// нечего, и заголовок над единственной группой только занимал строку
function renderLooks(looks) {
  const list = el("sheet-list");
  list.textContent = "";
  const grid = document.createElement("div");
  grid.className = "look-grid";
  looks.forEach((look) => grid.appendChild(lookTile(look)));
  list.appendChild(grid);
}

async function openLooks() {
  openSheet("Образ бойца", "Загружаю гардероб…");
  try {
    const response = await fetch("api/looks", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Гардероб не открылся.");
    const data = await response.json();
    el("sheet-note").textContent =
      "Здесь только свои образы, и смена между ними бесплатна. Новые "
      + "берут в барбершопе и в салоне красоты. На бой образ не влияет.";
    renderLooks(data.looks);
  } catch (error) {
    el("sheet-note").textContent = error.message;
  }
}

async function pickLook(look) {
  if (busy || look.current) return;
  busy = true;
  try {
    const data = await post("api/look", { code: look.code });
    render(data.card, true);
    renderLooks(data.looks);
    haptic((feedback) => feedback.notificationOccurred("success"));
  } catch (error) {
    popup("Не вышло", error.message);
  } finally {
    busy = false;
  }
}

function paintAvatar(box, card, clickable) {
  box.textContent = "";
  box.classList.toggle("clickable", clickable);
  const emoji = () => {
    const span = document.createElement("div");
    span.className = "emoji";
    span.textContent = card.avatar.emoji || "🥊";
    return span;
  };
  if (!card.avatar.url) {
    box.appendChild(emoji());
  } else {
    const img = document.createElement("img");
    img.src = card.avatar.url;
    img.alt = card.name;
    img.addEventListener("error", () => {
      // Образ не доехал — возвращаем значок, но машину из-за бойца не
      // убираем: она тут не при чём
      const car = box.querySelector(".avatar-car");
      box.textContent = "";
      box.appendChild(emoji());
      if (car) box.appendChild(car);
    });
    box.appendChild(img);
  }
  paintAvatarCar(box, card);
}

/** Машина за бойцом: полосой по верхнему краю рамки. Пешком — ничего.
 *
 * Слой второй из трёх: над фоном рамки, под самой фигурой. Порядок
 * держит css (`z-index`), а не порядок узлов, — поэтому машину можно
 * дописывать последней, не перекладывая образ.
 */
function paintAvatarCar(box, card) {
  box.classList.remove("has-car");
  if (!card.car || !card.car.image) return;
  const shot = document.createElement("img");
  shot.className = "avatar-car";
  // Вырезанная версия: у рамки свой фон, и студийный фон машины лёг бы
  // на него заплаткой. Нет вырезанной — берём обычную, с фоном: машина
  // с заплаткой лучше, чем её отсутствие
  shot.src = card.car.cutout || card.car.image;
  shot.alt = card.car.title;
  shot.title = card.car.title + " · дорога " + card.car.times_text;
  // Не доехала вырезанная — пробуем обычную, и только потом сдаёмся.
  // Совсем нет картинки — просто нет машины: подписью это не заменяют,
  // иначе за бойцом висела бы строка вместо машины
  shot.addEventListener("error", () => {
    if (card.car.cutout && shot.src !== card.car.image) {
      shot.src = card.car.image;
      return;
    }
    shot.remove();
    box.classList.remove("has-car");
  });
  box.classList.add("has-car");
  box.appendChild(shot);
}

function renderAvatar(card) {
  // Образ меняют на карточке персонажа, в инвентаре рамка просто показывает
  paintAvatar(el("hero-avatar"), card, Boolean(card.is_self));
  paintAvatar(el("avatar"), card, false);
}

// Здоровье тикает на клиенте: сервер отдаёт срез, дальше считаем сами
let health = null;
let ticker = null;

function paintOneBar(prefix) {
  const bar = el(prefix + "hp");
  if (!bar) return;
  const percent = health.max ? Math.min(100, (health.current / health.max) * 100) : 0;
  bar.classList.remove("green", "yellow", "red");
  bar.classList.add(percent < 20 ? "red" : percent < 80 ? "yellow" : "green");
  el(prefix + "hp-fill").style.width = percent.toFixed(1) + "%";
  el(prefix + "hp-text").textContent =
    num(Math.floor(health.current)) + " / " + num(health.max);

  const note = el(prefix + "hp-note");
  if (percent >= 80) {
    note.textContent =
      health.current >= health.max
        ? "🟢 Полный порядок — можно на ринг"
        : "🟢 Можно на ринг, здоровье ещё затягивается";
  } else {
    const left = Math.max(0, Math.ceil((health.max * 0.8 - health.current) / health.rate));
    const minutes = Math.floor(left / 60);
    const seconds = left % 60;
    const time = minutes ? `${minutes} мин ${seconds} сек` : `${seconds} сек`;
    note.textContent = `${percent < 20 ? "🔴" : "🟡"} Драться можно с 80% — через ${time}`;
  }
}

function paintHealth() {
  // Полоска стоит в инвентаре, на карточке персонажа и в больнице:
  // тикают все три. В больнице она главная — за ней туда и приходят
  if (!health) return;
  paintOneBar("");
  paintOneBar("hero-");
  paintOneBar("hospital-");
}

function startHealthTicker(hp) {
  health = {
    current: hp.current,
    max: hp.max,
    rate: hp.max / (hp.regen_seconds || 600),
  };
  paintHealth();
  if (ticker) clearInterval(ticker);
  // Один таймер на всё, что тикает: здоровье затягивается, эффекты догорают
  ticker = setInterval(() => {
    paintEffects();
    if (health.current >= health.max) return;
    health.current = Math.min(health.max, health.current + health.rate);
    paintHealth();
  }, 1000);
}

function renderHead(prefix, card) {
  el(prefix + "class").textContent = card.fclass.emoji;
  // Значок подписки идёт с именем везде, где боец назван по имени
  el(prefix + "name").textContent =
    card.pro && card.pro.active ? card.name + " " + card.pro.badge : card.name;
  el(prefix + "level").textContent = "[" + card.level + "]";
}

// Последняя карточка: по ней рисуется кнопка входа на работу в шапке
// того дома, где боец стоит. Карточка перерисовывается часто, и держать
// её здесь дешевле, чем спрашивать сервер на каждом переключении экрана
let cardData = null;

function render(card, keepTab) {
  // Карточка в руках — значит, запуск состоялся. Прошлый срыв прощаем:
  // после удачного повтора всё идёт обычным порядком
  launchBroken = false;
  cardData = card;
  renderHead("bag-", card);
  renderHead("hero-", card);
  document.title = card.name + " [" + card.level + "]";

  startHealthTicker(card.hp);
  startEffects(card.effects, card.injury);
  renderAvatar(card);
  renderSlots(el("slots-left"), card.slots.left, card.is_self);
  renderSlots(el("slots-right"), card.slots.right, card.is_self);
  // Кукла персонажа — для показа: нажатие рассказывает о вещи, а снимают
  // её в инвентаре
  renderSlots(el("hero-slots-left"), card.slots.left, card.is_self, true);
  renderSlots(el("hero-slots-right"), card.slots.right, card.is_self, true);
  renderSkills(card);
  renderClanMarks(card);
  renderDaily(card);
  renderPapers(card);
  // Карточка приезжает после каждого действия: состояние выборов в ней
  // свежее того, что держит плашка в углу
  if (card.is_self && card.ballot) setBallot(card.ballot);
  renderBag(card);
  // Рюкзак поменялся — значит поменялось и то, что можно выставить на
  // комиссию. Без этого экран комиссионки остаётся с прежним списком: он
  // грузится один раз, и надетая или проданная вещь висит в нём как живая.
  marketFollowsBag();
  paintCity(card);

  fillStats(el("stats"), card);

  // Раздача очков — только на своей карточке: чужие характеристики не наши
  cardStats = card.is_self ? card.stats : [];
  freePoints = card.is_self ? card.progress.free_points : 0;
  paintUpgrade();
  paintMastery(card);

  // Шкала опыта стоит наверху карточки, отдельным блоком. Свободные
  // очки в ней не повторяем: их показывает и считает блок раздачи
  const progress = el("progress");
  progress.textContent = "";
  progress.appendChild(experienceBar(card));
  progress.classList.toggle("hidden", !card.progress);

  renderHeroSheet(card);

  el("foot").textContent =
    card.fclass.emoji + " " + card.fclass.title + " — " + card.fclass.tagline;

  hideLoader();
  // Чужую карточку показываем одним экраном: ни панели, ни рюкзака
  el("bar").classList.toggle("hidden", !card.is_self);
  // Панель только что показали — теперь её можно померить
  fitBar();
  pickClubSection(clubSection);
  if (!keepTab) showTab("hero");
}

// Где боец стоит, по последней карточке: по этому и решается, чем
// показывать экран клуба и что на нём можно
let myPlace = null;

// ---------- тренажёрный зал ----------
//
// Экран собран сверху вниз по срочности: идущая тренировка, потом слот, к
// которому можно присоединиться, потом накопленное, и только затем
// расписание на неделю. Абонемента нет — всё остальное не показываем
// вовсе: без него в зал не пускают, и полоса прогресса под запертой
// дверью только дразнит.
//
// Часы тикают на странице, а очко засчитывает сервер. Страница лишь
// перестаёт ждать и спрашивает заново, когда пятнадцать минут вышли:
// решать, отработана ли тренировка, ей нельзя — она не видит, в зале ли
// боец на самом деле.

let gymData = null;
let gymBusy = false;
let gymTimer = null;

// Две вкладки: занятия и абонемент. Без абонемента вкладок нет вовсе —
// выбирать не из чего, и вторая была бы единственной
const GYM_TABS = [
  ["train", "Тренировки"],
  ["pass", "Абонемент"],
];
let gymTab = "train";

function pickGymTab(name) {
  gymTab = name;
  if (gymData) renderGym(gymData);
}

async function loadGym() {
  try {
    const response = await fetch("api/gym", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("gym-note").textContent = "Зал не открылся.";
      return;
    }
    renderGym(await response.json());
  } catch (error) {
    el("gym-note").textContent = error.message;
  }
}

async function gymAction(payload) {
  if (gymBusy) return;
  gymBusy = true;
  try {
    const response = await fetch("api/gym", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Зал", data.error || "Не получилось.");
      await loadGym();
      return;
    }
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderGym(data);
    if (data.said) popup("Зал", data.said);
  } catch (error) {
    popup("Зал", "Сервер не ответил.");
  } finally {
    gymBusy = false;
  }
}

function renderGym(data) {
  gymData = data;
  el("shop-purse-gym").textContent = "";
  el("shop-purse-gym").appendChild(purse(data.credits));
  el("gym-note").textContent = data.said || gymHint(data);

  const body = el("gym-body");
  body.textContent = "";
  if (!data.pass.active) {
    body.appendChild(walletBar(data.purse, loadGym));
    body.appendChild(passShelf(data));
    return;
  }

  const tabs = document.createElement("div");
  tabs.className = "bubbles";
  tabs.id = "gym-tabs";
  GYM_TABS.forEach(([code, label]) => {
    tabs.appendChild(chip(label, gymTab === code, () => pickGymTab(code)));
  });
  body.appendChild(tabs);

  if (gymTab === "pass") {
    body.appendChild(passTab(data));
    return;
  }
  body.appendChild(walletBar(data.purse, loadGym));
  if (data.visit && data.visit.stat) body.appendChild(visitBox(data.visit));
  else body.appendChild(slotBox(data));
  body.appendChild(dayLine(data.day));
  body.appendChild(progressBox(data));
  body.appendChild(scheduleBox(data.schedule));
  startGymClock();
}

/** Вкладка «Абонемент»: что есть, почём докупать и что ещё продают. */
function passTab(data) {
  const box = document.createElement("div");
  box.appendChild(walletBar(data.purse, loadGym));
  box.appendChild(passLine(data.pass));
  box.appendChild(dayPrices(data.day));
  box.appendChild(passShelf(data, "Продлить абонемент"));
  return box;
}

/** Прайс дня лесенкой: во что обойдётся день, если ходить до вечера. */
function dayPrices(day) {
  const box = document.createElement("section");
  box.className = "day-prices";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Занятия в день";
  box.appendChild(head);

  day.prices.forEach((row) => {
    const line = document.createElement("div");
    line.className = "day-price"
      + (row.number <= day.taken ? " spent" : "")
      + (row.number === day.taken + 1 ? " next" : "");
    const number = document.createElement("span");
    number.className = "day-price-number";
    number.textContent = row.number + "-е";
    const price = document.createElement("span");
    price.className = "day-price-value";
    price.textContent = row.free ? "по абонементу" : num(row.price) + " 💰";
    line.append(number, price);
    box.appendChild(line);
  });

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = day.full
    ? "На сегодня всё: " + day.limit + " занятий — это потолок суток."
    : "Сегодня занято " + day.taken + " из " + day.limit + ".";
  box.appendChild(note);
  return box;
}

/** Строка под кнопкой: сколько сегодня взято и почём следующее. */
function dayLine(day) {
  const box = document.createElement("p");
  box.className = "gym-day-line";
  box.textContent = day.full
    ? "Сегодня отработано " + day.taken + " из " + day.limit + " — на сегодня всё."
    : "Сегодня " + day.taken + " из " + day.limit + " · следующее "
      + (day.price ? num(day.price) + " 💰" : "по абонементу");
  return box;
}

function gymHint(data) {
  if (!data.pass.active) {
    return "Без абонемента на тренировки не пускают.";
  }
  if (data.visit && data.visit.stat) return "Идёт тренировка. Не уходи из зала.";
  if (data.day && data.day.full) {
    return "На сегодня всё: " + data.day.limit + " занятий — потолок суток.";
  }
  if (data.now && data.now.state === "open") return "Занятие идёт — можно вставать.";
  if (data.now && data.now.state === "late") {
    return "Занятие заканчивается: записываться поздно.";
  }
  if (data.now && data.now.state === "full") {
    return "В этом занятии мест нет. Приходи на следующее.";
  }
  if (data.now && data.now.state === "done") {
    return "В этом занятии ты уже отработал. Следующее — по расписанию.";
  }
  if (data.now && data.now.state === "training") {
    return "Ты стоишь на этом занятии.";
  }
  return "Сейчас занятий нет. Ближайшее — в расписании.";
}

// ---------- абонемент ----------

function passShelf(data, title) {
  const box = document.createElement("section");
  box.className = "tickets";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = title || "Абонемент";
  box.appendChild(head);
  data.pass.tickets.forEach((ticket) => box.appendChild(ticketCard(ticket)));
  return box;
}

function ticketCard(ticket) {
  const box = document.createElement("div");
  box.className = "ticket";

  const title = document.createElement("div");
  title.className = "ticket-title";
  title.textContent = ticket.title;
  const note = document.createElement("div");
  note.className = "ticket-note";
  note.textContent = ticket.note;
  // Цена дня — по ней и видно, что год выгоднее месяца
  const perDay = document.createElement("div");
  perDay.className = "ticket-day";
  perDay.textContent = ticket.per_day + " 💰 в день";
  box.append(title, note, perDay);

  box.appendChild(
    button(num(ticket.price) + " 💰", {
      // Цену с кнопки не снимаем, даже когда платить нечем: по ней и
      // видно, сколько не хватает
      disabled: !ticket.affordable,
      hint: "Не хватает кредитов: абонемент стоит " + num(ticket.price) + " 💰.",
      onClick: () => gymAction({ action: "pass", code: ticket.code }),
    })
  );
  return box;
}

function passLine(ticket) {
  const box = document.createElement("p");
  box.className = "gym-pass";
  box.textContent =
    "🎟 Абонемент до " + ticket.until + " — осталось "
    + ticket.days_left + " " + plural(ticket.days_left, "день", "дня", "дней");
  return box;
}

// ---------- идущая тренировка и ближайший слот ----------

function visitBox(visit) {
  const box = document.createElement("section");
  box.className = "gym-now training";

  const title = document.createElement("div");
  title.className = "gym-now-title";
  title.textContent = visit.emoji + " " + visit.title;
  const clock = document.createElement("div");
  clock.className = "gym-clock";
  clock.id = "gym-clock";
  box.append(title, clock);

  box.appendChild(
    button("Уйти с тренировки", {
      secondary: true,
      onClick: () => gymAction({ action: "leave" }),
    })
  );
  const note = document.createElement("p");
  note.className = "gym-now-note";
  note.textContent = "Уйдёшь из зала до конца — занятие не зачтётся.";
  box.appendChild(note);
  return box;
}

function slotBox(data) {
  const box = document.createElement("section");
  box.className = "gym-now";
  const slot = data.now && data.now.id ? data.now : data.next;
  if (!slot || !slot.id) return box;

  const title = document.createElement("div");
  title.className = "gym-now-title";
  title.textContent = slot.emoji + " " + slot.title;
  const when = document.createElement("div");
  when.className = "gym-now-when";
  when.textContent = slot.clock + " · " + slot.gains;
  box.append(title, when);

  // Кнопка живёт при идущем слоте, а не в строке табло: сорок две кнопки
  // на расписании означали бы сорок один отказ
  // Сколько мест занято — видно до того, как нажмёшь
  const seats = document.createElement("div");
  seats.className = "gym-now-seats";
  seats.textContent = "Мест занято: " + slot.taken + " из " + slot.limit;
  box.appendChild(seats);

  if (data.now && data.now.state === "open" && !data.day.full) {
    const price = data.day.price;
    box.appendChild(
      button(
        "Присоединиться · " + (price ? num(price) + " 💰" : "по абонементу"),
        {
          // Цену с кнопки не снимаем, даже когда платить нечем.
          // Хватает ли денег, решает сервер: кошелька два, и сравнение с
          // наличными запирало кнопку тому, у кого деньги на счету
          disabled: !data.day.affordable,
          hint: "Занятие сверх абонемента стоит " + num(price)
            + " 💰, а " + purseNote(data.purse) + ".",
          onClick: () => gymAction({ action: "join" }),
        }
      )
    );
  } else {
    const note = document.createElement("p");
    note.className = "gym-now-note";
    note.textContent = data.now && data.now.id
      ? gymHint(data)
      : "Ближайшее занятие — " + slot.clock + ".";
    box.appendChild(note);
  }
  return box;
}

/** Часы тренировки тикают на странице, а очко засчитывает сервер. */
function startGymClock() {
  stopGymClock();
  if (!gymData || !gymData.visit || !gymData.visit.stat) return;
  gymTimer = setInterval(tickGym, 1000);
  tickGym();
}

function stopGymClock() {
  if (gymTimer) clearInterval(gymTimer);
  gymTimer = null;
}

function tickGym() {
  const shown = el("gym-clock");
  if (!shown || !gymData || !gymData.visit) return;
  const left = Math.max(0, gymData.visit.until - Math.floor(Date.now() / 1000));
  if (!left) {
    // Время вышло — спрашиваем сервер: отработана ли тренировка, решает он
    stopGymClock();
    loadGym();
    return;
  }
  shown.textContent = "Осталось " + fullClock(left);
}

// ---------- прогресс ----------

function progressBox(data) {
  const box = document.createElement("section");
  box.className = "gym-progress";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Прогресс";
  box.appendChild(head);
  data.progress.forEach((row) => box.appendChild(progressRow(row)));

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    "Улучшения дорожают: " + data.steps.join(", ") + " тренировок. "
    + "Всего на пять — " + data.total + ".";
  box.appendChild(note);
  return box;
}

function progressRow(row) {
  const box = document.createElement("div");
  box.className = "grow" + (row.ready ? " ready" : "") + (row.maxed ? " maxed" : "");

  const head = document.createElement("div");
  head.className = "grow-head";
  const title = document.createElement("span");
  title.className = "grow-title";
  title.textContent = row.emoji + " " + row.title;
  const ups = document.createElement("span");
  ups.className = "grow-ups";
  ups.textContent = row.ups + " / " + row.max_ups;
  head.append(title, ups);
  box.appendChild(head);

  const bar = document.createElement("div");
  bar.className = "grow-bar";
  const fill = document.createElement("div");
  fill.className = "grow-fill";
  fill.style.width = row.percent + "%";
  bar.appendChild(fill);
  box.appendChild(bar);

  const said = document.createElement("div");
  said.className = "grow-note";
  said.textContent = row.maxed
    ? "Потолок зала: больше не растёт"
    : row.training_emoji + " " + row.training + " · " + row.points + " из "
      + row.price;
  box.appendChild(said);

  if (!row.maxed) {
    box.appendChild(
      button("Улучшить · +" + row.gain, {
        disabled: !row.ready,
        hint: "Не хватает тренировок: нужно ещё " + row.left + ".",
        onClick: () => gymAction({ action: "upgrade", stat: row.stat }),
      })
    );
  }
  return box;
}

// ---------- расписание ----------

function scheduleBox(days) {
  const box = document.createElement("section");
  box.className = "gym-schedule";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Расписание на неделю";
  box.appendChild(head);
  days.forEach((day) => box.appendChild(scheduleDay(day)));
  return box;
}

function scheduleDay(day) {
  const box = document.createElement("div");
  box.className = "gym-day" + (day.today ? " today" : "");
  const head = document.createElement("div");
  head.className = "gym-day-head";
  head.textContent = day.title;
  box.appendChild(head);
  day.slots.forEach((slot) => box.appendChild(scheduleSlot(slot)));
  return box;
}

// Значками, а не словами: в строке расписания на слово места нет, а
// часы и галочка читаются с одного взгляда
const SLOT_MARKS = {
  open: "идёт",
  late: "заканчивается",
  training: "🕗",
  done: "✅",
  full: "мест нет",
  past: "",
  ahead: "",
};

function scheduleSlot(slot) {
  const box = document.createElement("div");
  box.className = "gym-slot " + slot.state;

  const clock = document.createElement("span");
  clock.className = "gym-slot-clock";
  clock.textContent = slot.clock;
  const title = document.createElement("span");
  title.className = "gym-slot-title";
  title.textContent = slot.emoji + " " + slot.title;
  box.append(clock, title);

  const mark = SLOT_MARKS[slot.state];
  if (mark) {
    const tag = document.createElement("span");
    tag.className = "gym-slot-mark";
    tag.textContent = mark;
    box.appendChild(tag);
  }
  return box;
}

// ---------- Vegas Банк ----------
//
// Три вкладки: «Новый продукт», «Счета» и «Банкомат». Порядок в них от
// пустого банка к обжитому, а открывается банк на той, которая бойцу
// сейчас нужна: без счёта — на «Новом продукте», со счётом — на «Счетах».
// Открывать пустой банкомат человеку, которому нечего снимать, незачем.

let bankData = null;
let bankTab = "";
let bankBusy = false;
// За какой срок просим выписку: число дней (0 — всё время) или свои
// границы в секундах. Срок живёт на странице, а не на сервере: сервер
// отвечает на тот вопрос, который ему задали
let bankDays = 30;
let bankSince = 0;
let bankUntil = 0;

function pickBankTab(name) {
  bankTab = name;
  if (bankData) renderBank(bankData);
}

/** Строка запроса выписки: либо срок в днях, либо свои границы. */
function statementQuery() {
  if (bankSince || bankUntil) {
    return "?since=" + bankSince + "&until=" + bankUntil;
  }
  return "?days=" + bankDays;
}

function pickStatement(days) {
  bankDays = days;
  bankSince = 0;
  bankUntil = 0;
  loadBank();
}

async function loadBank() {
  try {
    const response = await fetch("api/bank" + statementQuery(), {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("bank-note").textContent = "Банк не открылся.";
      return;
    }
    renderBank(await response.json());
  } catch (error) {
    el("bank-note").textContent = error.message;
  }
}

async function bankAction(payload) {
  if (bankBusy) return;
  bankBusy = true;
  try {
    const response = await fetch("api/bank", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Банк", data.error || "Не получилось.");
      await loadBank();
      return;
    }
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderBank(data);
    if (data.said) popup("Банк", data.said);
  } catch (error) {
    popup("Банк", "Сервер не ответил.");
  } finally {
    bankBusy = false;
  }
}

function renderBank(data) {
  bankData = data;
  el("shop-purse-bank").textContent = "";
  el("shop-purse-bank").appendChild(purse(data.credits));
  el("bank-note").textContent = data.said || bankHint(data);

  // Без счёта показывать в «Счетах» и «Банкомате» нечего: банк
  // открывается там, где бойцу есть что делать
  if (!bankTab) bankTab = data.account.open ? "accounts" : "new";
  if (!data.account.open) bankTab = "new";

  const body = el("bank-body");
  body.textContent = "";

  const tabs = document.createElement("div");
  tabs.className = "bubbles";
  tabs.id = "bank-tabs";
  data.tabs.forEach((tab) => {
    tabs.appendChild(
      chip(tab.title, bankTab === tab.code, () => pickBankTab(tab.code))
    );
  });
  body.appendChild(tabs);

  if (bankTab === "new") body.appendChild(newProductTab(data));
  else if (bankTab === "atm") body.appendChild(atmTab(data));
  else if (bankTab === "log") body.appendChild(statementTab(data));
  else if (bankTab === "deposits") body.appendChild(depositsTab(data));
  else if (bankTab === "loans") body.appendChild(loansTab(data));
  else body.appendChild(accountsTab(data));
}

// ---------- вклады и кредиты ----------
//
// То, за что банк и зовётся банком: он платит за чужие деньги и берёт за
// свои. Считает всё сервер — и доход вклада, и аннуитет: повторять
// ставку и формулу на странице значило бы однажды разойтись с банком в
// цене. Страница рисует таблицу, которую ей дали.

function depositsTab(data) {
  const box = document.createElement("div");
  const state = (data.credit || {}).deposit || {};

  const shelf = document.createElement("section");
  shelf.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "💰 Вклад под " + state.rate + "% годовых";
  shelf.appendChild(head);

  shelf.appendChild(
    paperRows([
      ["Минимум", num(state.min) + " 💰"],
      ["Ставка", state.rate + "% годовых"],
      ["Срок", "1, 2 или 3 месяца"],
      ["На счету", num(state.balance) + " 💰"],
    ])
  );

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Вклад открывают со счёта и возвращают на счёт. Срок — обещание, а "
    + "не замок: забрать можно когда угодно, но досрочный вклад процентов "
    + "не приносит.";
  shelf.appendChild(note);

  // По кнопке на срок: в каждой — что принесёт самый малый вклад
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  (state.terms || []).forEach((term) => {
    buttons.appendChild(
      button(term.months + " мес. · +" + num(term.income) + " 💰 с " + num(state.min), {
        secondary: true,
        disabled: !state.can_open,
        hint: "Вклад открывают со счёта, и на нём нужно не меньше "
          + num(state.min) + " 💰.",
        onClick: () =>
          openMoneySheet({
            title: "Вклад на " + term.months + " мес.",
            note: "Со счёта: " + num(state.balance) + " 💰, от " + num(state.min),
            min: state.min,
            max: state.balance,
            hint: "На счету не хватает: вклад открывают от "
              + num(state.min) + " 💰.",
            onSum: (amount) =>
              bankAction({
                action: "open_deposit",
                amount: amount,
                months: term.months,
              }),
          }),
      })
    );
  });
  shelf.appendChild(buttons);
  box.appendChild(shelf);

  const rows = state.rows || [];
  const mine = document.createElement("section");
  mine.className = "shelf";
  const head2 = document.createElement("h2");
  head2.className = "shelf-head";
  head2.textContent = "Мои вклады";
  const count = document.createElement("span");
  count.className = "shelf-count";
  count.textContent = rows.length
    ? rows.length + " " + plural(rows.length, "вклад", "вклада", "вкладов")
      + " на " + num(state.total) + " 💰"
    : "ни одного";
  head2.appendChild(count);
  mine.appendChild(head2);
  if (!rows.length) {
    const empty = document.createElement("p");
    empty.className = "shelf-empty";
    empty.textContent = "Вкладов нет. Их можно открыть сколько угодно: "
      + "вклад это сделка, а не кошелёк.";
    mine.appendChild(empty);
  }
  rows.forEach((one) => mine.appendChild(depositCard(one)));
  box.appendChild(mine);
  return box;
}

function depositCard(one) {
  const box = document.createElement("article");
  box.className = "paper" + (one.ripe ? " ready" : "");
  box.appendChild(
    paperRows([
      ["Вклад", num(one.amount) + " 💰 на " + one.months + " мес."],
      ["К сроку", num(one.total) + " 💰 · доход " + num(one.income)],
      [one.ripe ? "Срок" : "Осталось", one.ripe ? "вышел" : one.left_text],
      ["Открыт", one.opened],
    ])
  );
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button(one.ripe ? "Забрать с процентами" : "Забрать досрочно", {
      secondary: !one.ripe,
      onClick: () =>
        one.ripe
          ? bankAction({ action: "close_deposit", id: one.id })
          : askConfirm(
              "Забрать досрочно?",
              "Проценты не начислят: банк платит за срок, а срок не вышел. "
                + "Вернётся ровно " + num(one.amount) + " 💰.",
              "Забрать"
            ).then((ok) =>
              ok ? bankAction({ action: "close_deposit", id: one.id }) : null
            ),
    })
  );
  box.appendChild(buttons);
  return box;
}

function loansTab(data) {
  const box = document.createElement("div");
  const state = (data.credit || {}).loan || {};
  const mine = state.mine || {};

  if (mine.amount) {
    box.appendChild(loanCard(state, mine));
    return box;
  }

  const shelf = document.createElement("section");
  shelf.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🏦 Кредит под " + state.rate + "% годовых";
  shelf.appendChild(head);

  shelf.appendChild(
    paperRows([
      ["Сумма", num(state.min) + " – " + num(state.max) + " 💰"],
      ["Срок", state.terms[0] + " – " + state.terms[state.terms.length - 1]
        + " месяцев"],
      ["Платёж", "аннуитетный, раз в месяц с карты"],
      ["Твой доход", num(state.weekly) + " 💰 в неделю"],
      ["Просрочка", state.late_rate + "% в день от платежа"],
    ])
  );

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Платёж не может быть больше недельного дохода — это и есть главное "
    + "условие. Выдача моментальная, на карту; первое списание ровно через "
    + "месяц.";
  shelf.appendChild(note);

  if (state.why) {
    const why = document.createElement("p");
    why.className = "thing-warn";
    why.textContent = state.why;
    shelf.appendChild(why);
  }
  box.appendChild(shelf);

  box.appendChild(loanCalc(state));
  return box;
}

/** Калькулятор: по строке на срок, с платежом и потолком суммы. */
function loanCalc(state) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Калькулятор";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Чем дольше срок, тем меньше платёж и больше переплата. Серая строка "
    + "значит, что такой платёж твой доход не выносит.";
  box.appendChild(note);

  const list = document.createElement("ul");
  list.className = "rows paper-rows";
  list.id = "loan-calc";
  (state.calc || []).forEach((row) => {
    const li = document.createElement("li");
    if (!row.fits) li.className = "dim";
    const left = document.createElement("span");
    left.className = "label";
    left.textContent = row.months + " мес.";
    const right = document.createElement("span");
    right.className = "value";
    right.textContent = row.fits
      ? "до " + num(row.top) + " 💰 · платёж " + num(row.payment)
        + " 💰 · переплата " + num(row.overpay)
      : "платёж от " + num(row.min_payment) + " 💰 — не по доходу";
    li.append(left, right);
    list.appendChild(li);
  });
  box.appendChild(list);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button(state.can_take ? "Взять кредит" : "Кредит недоступен", {
      disabled: !state.can_take,
      hint: state.why || "При твоём доходе банк не даст и минимальной суммы.",
      onClick: () => openLoanSheet(state),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Створка кредита: сперва срок, потом сумма. */
function openLoanSheet(state) {
  const terms = (state.calc || []).filter((row) => row.fits);
  if (!terms.length) {
    popup("Кредит", "При твоём доходе банк не даст и минимальной суммы.");
    return;
  }
  openSheet(
    "Взять кредит",
    "Сперва срок: от него зависит платёж и потолок суммы.",
    true
  );
  const list = document.createElement("div");
  list.className = "thing-buttons";
  terms.forEach((row) => {
    list.appendChild(
      button(row.months + " мес. · до " + num(row.top) + " 💰", {
        secondary: true,
        onClick: () => {
          closeSheet();
          openMoneySheet({
            title: "Кредит на " + row.months + " мес.",
            note:
              "От " + num(state.min) + " до " + num(row.top) + " 💰. Платёж "
              + "посчитает банк: при потолке — " + num(row.payment) + " 💰 в месяц",
            min: state.min,
            max: row.top,
            hint: "Такую сумму банк не даст.",
            onSum: (amount) =>
              bankAction({
                action: "loan",
                amount: amount,
                months: row.months,
              }),
          });
        },
      })
    );
  });
  el("sheet-list").appendChild(list);
}

/** Свой кредит: график, долг и пени. */
function loanCard(state, mine) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🏦 Мой кредит";
  if (mine.late) {
    const mark = document.createElement("span");
    mark.className = "shelf-count";
    mark.textContent = "просрочка";
    head.appendChild(mark);
  }
  box.appendChild(head);

  const rows = [
    ["Выдан", num(mine.amount) + " 💰 · " + mine.taken],
    ["Платёж", num(mine.payment) + " 💰 в месяц"],
    ["Внесено", mine.paid + " из " + mine.months],
    ["Осталось выплатить", num(mine.body_left) + " 💰"],
  ];
  if (mine.pays_left) {
    // Час списания уже мог пройти: тогда «через» не о чем говорить
    rows.push([
      "Следующее списание",
      mine.due_text ? mine.due + " · через " + mine.due_text : mine.due,
    ]);
  }
  if (mine.late) {
    rows.push(["Просрочено", num(mine.owed) + " 💰"]);
    rows.push([
      "Пени",
      num(mine.penalty) + " 💰 · " + state.late_rate + "% в день"
        + (mine.late_days ? " · дней " + mine.late_days : ""),
    ]);
    rows.push(["Всего к оплате", num(mine.debt) + " 💰"]);
  }
  box.appendChild(paperRows(rows));

  const note = document.createElement("p");
  note.className = mine.late ? "thing-warn" : "thing-note";
  note.textContent = mine.late
    ? "Пени капают каждый день, пока долг не погашен. Списание идёт с "
      + "карты само, как только на ней появятся деньги."
    : "Списание с карты идёт само, ровно через месяц после выдачи и "
      + "дальше месяц в месяц. Приходить за этим в банк не надо.";
  box.appendChild(note);

  if (mine.late) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Погасить просрочку · " + num(mine.debt) + " 💰", {
        onClick: () => bankAction({ action: "repay" }),
      })
    );
    box.appendChild(buttons);
  }
  return box;
}

// ---------- вкладка «Выписка» ----------
//
// Банк видит только счёт: наличные ходят из рук в руки и следа не
// оставляют. Поэтому выписка — про карту, и говорит об этом сама, а не
// оставляет бойца гадать, почему покупки за наличные в ней не видно.

function statementTab(data) {
  const box = document.createElement("div");
  const log = data.statement || { rows: [], periods: [] };

  const periods = document.createElement("div");
  periods.className = "bubbles";
  periods.id = "log-periods";
  (log.periods || []).forEach((one) => {
    periods.appendChild(
      chip(one.title, !log.custom && one.on, () => pickStatement(one.days))
    );
  });
  periods.appendChild(
    chip("Свой срок", Boolean(log.custom), () => openPeriodSheet())
  );
  box.appendChild(periods);

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = log.custom
    ? "Выписка: " + (log.since || "начало") + " — " + (log.until || log.now)
    : "Выписка" + (log.days ? " за " + log.days + " дней" : " за всё время");
  box.appendChild(head);

  const sums = document.createElement("div");
  sums.className = "log-sums";
  [
    ["Поступления", log.income, "plus"],
    ["Списания", log.spent, "minus"],
  ].forEach(([title, money, mark]) => {
    const cell = document.createElement("div");
    // `log-plus`, а не `plus`: голым словом `plus` зовётся круглая синяя
    // кнопка кошелька, и сумма прихода надевала её одежду
    cell.className = "log-sum log-" + mark;
    const name = document.createElement("span");
    name.className = "log-sum-title";
    name.textContent = title;
    const sum = document.createElement("span");
    sum.className = "log-sum-money";
    sum.textContent = (mark === "plus" ? "+" : "−") + num(money || 0) + " 💰";
    cell.append(name, sum);
    sums.appendChild(cell);
  });
  box.appendChild(sums);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = log.note || "";
  box.appendChild(note);

  const list = document.createElement("div");
  list.className = "log-list";
  (log.rows || []).forEach((row) => list.appendChild(logRow(row)));
  box.appendChild(list);
  return box;
}

function logRow(row) {
  const box = document.createElement("div");
  box.className = "log-row";

  const left = document.createElement("div");
  left.className = "log-what";
  const note = document.createElement("div");
  note.className = "log-note";
  note.textContent = row.note;
  const when = document.createElement("div");
  when.className = "log-when";
  when.textContent = row.when + " · " + row.kind_title;
  left.append(note, when);
  // За что платили. Старым строкам комментария взять негде: до него
  // выписка помнила только дом, и дорисовывать его задним числом не из
  // чего — такая строка остаётся в две строки
  if (row.about) {
    const about = document.createElement("div");
    about.className = "log-about";
    about.textContent = row.about;
    left.appendChild(about);
  }
  box.appendChild(left);

  const right = document.createElement("div");
  right.className = "log-money";
  const sum = document.createElement("div");
  sum.className = "log-sum-value " + (row.plus ? "log-plus" : "log-minus");
  sum.textContent = (row.plus ? "+" : "−") + num(Math.abs(row.amount)) + " 💰";
  const rest = document.createElement("div");
  rest.className = "log-rest";
  rest.textContent = "остаток " + num(row.balance) + " 💰";
  right.append(sum, rest);
  box.appendChild(right);
  return box;
}

/** Свой срок: две даты и кнопка. Любой срок — значит любой. */
function openPeriodSheet() {
  openSheet("Свой срок", "Выписка за выбранные дни включительно", true);
  const list = el("sheet-list");

  const since = document.createElement("input");
  since.type = "date";
  since.className = "field-input";
  since.id = "log-since";
  list.appendChild(since);

  const until = document.createElement("input");
  until.type = "date";
  until.className = "field-input";
  until.id = "log-until";
  list.appendChild(until);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Показать", {
      onClick: () => {
        const from = Date.parse(el("log-since").value);
        const to = Date.parse(el("log-until").value);
        if (!from && !to) {
          popup("Выписка", "Выбери хотя бы одну дату.");
          return;
        }
        bankDays = 0;
        bankSince = from ? Math.floor(from / 1000) : 0;
        // Последний день входит в срок целиком: до его полуночи
        bankUntil = to ? Math.floor(to / 1000) + 24 * 60 * 60 - 1 : 0;
        closeSheet();
        loadBank();
      },
    })
  );
  buttons.appendChild(
    button("Отменить", { secondary: true, onClick: () => closeSheet() })
  );
  list.appendChild(buttons);
}

function bankHint(data) {
  if (!data.account.open) {
    return "Счёт открывается сразу и ничего не стоит.";
  }
  if (!data.bank_card.open) {
    return "Карта даёт скидки в городе и платит прямо со счёта.";
  }
  if (!data.bank_card.works) {
    return "Карта не обслуживается: пополни счёт, и она заработает.";
  }
  return "Счёт и карта на месте. Снять наличные — в банкомате.";
}

// ---------- вкладка «Новый продукт» ----------

function newProductTab(data) {
  const box = document.createElement("div");
  if (!data.account.open) box.appendChild(accountOffer(data.account));
  if (!data.bank_card.open) box.appendChild(cardOffer(data));
  if (data.account.open && data.bank_card.open) {
    const done = document.createElement("p");
    done.className = "screen-note";
    done.textContent =
      "Всё, что банк выдаёт, у тебя уже есть: счёт и карта. "
      + "Второй счёт и вторая карта на одного бойца не открываются.";
    box.appendChild(done);
  }
  box.appendChild(discountShelf(data.discounts));
  return box;
}

function accountOffer(account) {
  const box = document.createElement("section");
  box.className = "offer";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "💼 " + account.title;
  box.appendChild(head);

  box.appendChild(givesList(account.gives));

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = account.note;
  box.appendChild(note);

  box.appendChild(
    button("Открыть счёт — бесплатно", {
      onClick: () => bankAction({ action: "account" }),
    })
  );
  return box;
}

function cardOffer(data) {
  const card = data.bank_card;
  const box = document.createElement("section");
  box.className = "offer";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = card.emoji + " " + card.title;
  box.appendChild(head);

  box.appendChild(givesList(card.gives));

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = card.note;
  box.appendChild(note);

  // Счёта нет — кнопку не прячем, а объясняем: спрятанная кнопка не
  // говорит, чего не хватает
  const ready = data.account.open;
  box.appendChild(
    button("Выпустить карту · " + num(card.price) + " 💰", {
      disabled: !ready,
      hint: "Сначала открой счёт: карта выпускается к нему.",
      onClick: () => bankAction({ action: "card" }),
    })
  );
  return box;
}

function givesList(rows) {
  const list = document.createElement("ul");
  list.className = "gives";
  (rows || []).forEach((line) => {
    const item = document.createElement("li");
    item.textContent = line;
    list.appendChild(item);
  });
  return list;
}

/** Прайс скидок: где и сколько снимает карта. */
function discountShelf(rows) {
  const box = document.createElement("section");
  box.className = "day-prices";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Скидки по карте";
  box.appendChild(head);

  (rows || []).forEach((row) => {
    const line = document.createElement("div");
    line.className = "day-price";
    const where = document.createElement("span");
    where.className = "day-price-number";
    where.textContent = row.title;
    const off = document.createElement("span");
    off.className = "day-price-value";
    off.textContent = "−" + row.percent + "%";
    line.append(where, off);
    box.appendChild(line);
  });

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    "Где банк скидки не обещал — мастерская, комиссионка, лавка мага — "
    + "картой платится полная цена. На рынке из рук в руки карта не ходит.";
  box.appendChild(note);
  return box;
}

// ---------- вкладка «Счета» ----------

function accountsTab(data) {
  const box = document.createElement("div");
  box.appendChild(accountBox(data.account));
  if (data.bank_card.open) box.appendChild(bankCardBox(data.bank_card));
  else box.appendChild(cardOffer(data));
  box.appendChild(purseChoice(data));
  return box;
}

function accountBox(account) {
  const box = document.createElement("section");
  box.className = "account";
  const head = document.createElement("div");
  head.className = "account-head";
  head.textContent = "💼 " + account.title;
  const number = document.createElement("div");
  number.className = "account-number";
  number.id = "bank-number";
  number.textContent = account.number;
  // Номер называют вслух, чтобы принять перевод: нажал — скопировал
  number.title = "Нажми, чтобы скопировать";
  number.addEventListener("click", () => copyNumber(account.number));
  const sum = document.createElement("div");
  sum.className = "account-sum";
  sum.textContent = num(account.balance) + " 💰";
  box.append(head, number, sum);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = "По этому номеру тебе переведут деньги со счёта на счёт.";
  box.appendChild(note);
  return box;
}

function copyNumber(number) {
  try {
    navigator.clipboard.writeText(number);
    popup("Номер счёта", number + "\nСкопирован.");
  } catch (error) {
    // Буфера может не быть вовсе: тогда просто показываем номер целиком
    popup("Номер счёта", number);
  }
}

function bankCardBox(card) {
  const box = document.createElement("section");
  box.className = "plastic" + (card.works ? "" : " stale");

  const head = document.createElement("div");
  head.className = "plastic-head";
  const title = document.createElement("span");
  title.textContent = card.emoji + " " + card.title;
  const state = document.createElement("span");
  state.className = "plastic-state";
  state.textContent = card.state;
  head.append(title, state);

  const number = document.createElement("div");
  number.className = "plastic-number";
  number.textContent = card.number;
  const holder = document.createElement("div");
  holder.className = "plastic-holder";
  holder.textContent = card.holder;
  const paid = document.createElement("div");
  paid.className = "plastic-paid";
  paid.textContent = "Обслуживание оплачено по " + card.paid_until;
  box.append(head, number, holder, paid);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = card.works
    ? "Карта в «Документах» — там же, где полис и абонемент."
    : "На счету нет " + num(card.year_price) + " 💰 за год обслуживания. "
      + "Пополни счёт — карта заработает сама.";
  box.appendChild(note);
  return box;
}

/** Чем боец платит по умолчанию. Живёт в «Счетах»: это про деньги. */
function purseChoice(data) {
  const box = document.createElement("section");
  box.className = "purse-choice";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Чем платить в городе";
  box.appendChild(head);

  const row = document.createElement("div");
  row.className = "purse-row";
  data.purses.forEach((one) => {
    row.appendChild(purseChip(one));
  });
  box.appendChild(row);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = data.choice_note || data.purse.note;
  box.appendChild(note);
  return box;
}

function purseChip(one) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className =
    "purse-pick" + (one.chosen ? " on" : "") + (one.ready ? "" : " off");
  btn.dataset.purse = one.code;
  const title = document.createElement("span");
  title.className = "purse-pick-title";
  title.textContent = one.emoji + " " + one.title;
  const money = document.createElement("span");
  money.className = "purse-pick-money";
  money.textContent = num(one.money) + " 💰";
  btn.append(title, money);
  if (!one.ready) {
    btn.addEventListener("click", () =>
      popup("Банк", "Карты Vegas Банка у тебя нет — платить ею нечем.")
    );
  } else if (!one.chosen) {
    btn.addEventListener("click", () => choosePurse(one.code));
  }
  return btn;
}

// ---------- вкладка «Банкомат» ----------

function atmTab(data) {
  const box = document.createElement("div");

  const sums = document.createElement("div");
  sums.className = "atm-sums";
  sums.appendChild(atmSum("💰 Наличные", data.credits));
  sums.appendChild(atmSum("💼 На счету", data.account.balance));
  box.appendChild(sums);

  box.appendChild(
    moneyForm("Положить на счёт", "Положить", data.credits, (amount) =>
      bankAction({ action: "deposit", amount: amount })
    )
  );
  box.appendChild(
    moneyForm("Снять наличными", "Снять", data.account.balance, (amount) =>
      bankAction({ action: "withdraw", amount: amount })
    )
  );
  box.appendChild(sendForm(data));

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    "Банкомат и переводы — без комиссии: банк в клубе зарабатывает на "
    + "карте, а не на движении денег.";
  box.appendChild(note);
  return box;
}

function atmSum(title, amount) {
  const box = document.createElement("div");
  box.className = "atm-sum";
  const head = document.createElement("span");
  head.className = "atm-sum-title";
  head.textContent = title;
  const money = document.createElement("span");
  money.className = "atm-sum-money";
  money.textContent = num(amount) + " 💰";
  box.append(head, money);
  return box;
}

function moneyForm(title, action, most, onSend) {
  const box = document.createElement("section");
  box.className = "money-form";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = title;
  box.appendChild(head);

  const row = document.createElement("div");
  row.className = "money-row";
  const field = document.createElement("input");
  field.type = "number";
  field.className = "money-field";
  field.inputMode = "numeric";
  field.min = "1";
  field.max = String(most);
  field.placeholder = "Сколько";
  const all = document.createElement("button");
  all.type = "button";
  all.className = "money-all";
  all.textContent = "Всё";
  all.addEventListener("click", () => {
    field.value = String(most);
  });
  row.append(field, all);
  box.appendChild(row);

  box.appendChild(
    button(action, {
      disabled: most <= 0,
      hint: "Переносить нечего.",
      onClick: () => {
        const amount = Math.floor(Number(field.value) || 0);
        if (amount <= 0) {
          popup("Банк", "Сумма должна быть больше нуля.");
          return;
        }
        field.value = "";
        onSend(amount);
      },
    })
  );
  return box;
}

function sendForm(data) {
  const box = document.createElement("section");
  box.className = "money-form";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Перевести на чужой счёт";
  box.appendChild(head);

  const number = document.createElement("input");
  number.type = "text";
  number.className = "money-field wide";
  number.id = "bank-send-number";
  number.placeholder = "VB-0000-0000-0000";
  number.autocomplete = "off";
  box.appendChild(number);

  const row = document.createElement("div");
  row.className = "money-row";
  const field = document.createElement("input");
  field.type = "number";
  field.className = "money-field";
  field.inputMode = "numeric";
  field.min = "1";
  field.max = String(data.account.balance);
  field.placeholder = "Сколько";
  row.appendChild(field);
  box.appendChild(row);

  box.appendChild(
    button("Перевести", {
      disabled: data.account.balance <= 0,
      hint: "На счету пусто — переводить нечего.",
      onClick: () => {
        const amount = Math.floor(Number(field.value) || 0);
        if (!number.value.trim()) {
          popup("Банк", "Назови номер счёта получателя.");
          return;
        }
        if (amount <= 0) {
          popup("Банк", "Сумма должна быть больше нуля.");
          return;
        }
        bankAction({
          action: "send",
          number: number.value.trim(),
          amount: amount,
        });
      },
    })
  );
  return box;
}

// ---------- кошелёк на прилавке ----------
//
// Переключатель стоит на каждом экране с ценами, а не только в банке:
// выбирать, чем платить, надо там, где стоит цена. Цены на витрине уже
// посчитаны сервером под выбранный кошелёк — страница ничего не считает
// сама, иначе однажды показала бы скидку там, где её нет.

/** «наличными 50 💰» или «на счету 50 💰» — для отказа по деньгам.
 *
 * Та же строка, что у сервера, и по той же причине: кошелька два, и
 * отказ обязан называть тот, из которого здесь платят. Иначе боец с
 * тысячей на счету читает «не хватает» и не понимает, где его деньги.
 */
function purseNote(state) {
  if (!state) return "денег не хватает";
  return state.purse === "card"
    ? "на счету " + num(state.balance) + " 💰"
    : "наличными " + num(state.cash) + " 💰";
}

/** Сколько денег в том кошельке, которым здесь платят. */
function spendable(data) {
  const state = data && data.purse;
  if (!state) return data ? data.credits : 0;
  return state.purse === "card" ? state.balance : state.cash;
}

function walletBar(state, reload) {
  const box = document.createElement("section");
  box.className = "wallet";
  if (!state) return box;

  const row = document.createElement("div");
  row.className = "wallet-row";
  [
    ["cash", state.cash, true],
    ["card", state.balance, state.has_card && state.card_works && state.takes_card],
  ].forEach(([code, money, ready]) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className =
      "wallet-pick"
      + (state.purse === code ? " on" : "")
      + (ready ? "" : " off");
    btn.dataset.purse = code;
    // Значок слева во всю высоту кнопки, надписи справа — тем же
    // складом, что и плашки над рюкзаком: кошелёк выглядит одинаково
    // и там, где на него смотрят, и там, где им платят
    const sign = document.createElement("span");
    sign.className = "wallet-sign";
    sign.textContent = state.emoji[code] || "";
    dressWallet(sign, {
      image: (state.images || {})[code],
      emoji: state.emoji[code],
    });

    const side = document.createElement("span");
    side.className = "wallet-pick-side";
    const title = document.createElement("span");
    title.className = "wallet-pick-title";
    const name = document.createElement("span");
    name.className = "wallet-pick-name";
    name.textContent = state.titles[code];
    title.appendChild(name);
    // Сумма и скидка — одной строкой: скидка про цену, и стоять ей
    // рядом с деньгами, а не в углу поверх названия. В углу она
    // отъедала у «Карты Premium» ровно столько, что название не
    // помещалось ни на одном телефоне
    const line = document.createElement("span");
    line.className = "wallet-pick-line";
    const sum = document.createElement("span");
    sum.className = "wallet-pick-money";
    sum.textContent = num(money) + " 💰";
    line.appendChild(sum);
    side.append(title, line);
    btn.append(sign, side);
    // Скидка видна на самой кнопке: по ней и понятно, зачем переключать
    if (code === "card" && state.discount) {
      const off = document.createElement("span");
      off.className = "wallet-pick-off";
      off.textContent = "−" + state.discount + "%";
      line.appendChild(off);
    }
    if (ready && state.prefers !== code) {
      btn.addEventListener("click", () => choosePurse(code, reload));
    }
    row.appendChild(btn);
  });
  box.appendChild(row);

  const note = document.createElement("p");
  note.className = "wallet-note";
  note.textContent = state.note;
  box.appendChild(note);
  return box;
}

async function choosePurse(code, reload) {
  try {
    const data = await post("api/purse", { purse: code });
    if (data.card) render(data.card, true);
    if (reload) reload();
    else await loadBank();
  } catch (error) {
    popup("Банк", error.message);
  }
}

// ---------- HR-агентство ----------
//
// Доска из пяти мест. Место одно на город: занято — видно кем, и заявку
// подавать некуда. Тест приходит по нажатию «Подать заявку» и живёт
// ровно до ответа: верных ответов на странице нет вовсе, сверяет сервер.

let hrData = null;
let hrBusy = false;
let hrQuiz = null; // {code, questions, chosen}

async function loadHr() {
  try {
    const response = await fetch("api/hr", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("hr-note").textContent = "Агентство не открылось.";
      return;
    }
    renderHr(await response.json());
  } catch (error) {
    el("hr-note").textContent = error.message;
  }
}

async function hrAction(payload) {
  if (hrBusy) return;
  hrBusy = true;
  try {
    const response = await fetch("api/hr", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Агентство", data.error || "Не получилось.");
      await loadHr();
      return;
    }
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    if (data.quiz) {
      hrQuiz = { code: data.code, questions: data.quiz, chosen: [] };
    } else {
      hrQuiz = null;
    }
    renderHr(data);
    if (data.said) popup("Агентство", data.said);
  } catch (error) {
    popup("Агентство", "Сервер не ответил.");
  } finally {
    hrBusy = false;
  }
}

function renderHr(data) {
  hrData = data;
  el("hr-note").textContent = data.said || hrHint(data);

  const body = el("hr-body");
  body.textContent = "";

  // Идёт тест — на экране только он: уходить с половины некуда, а
  // доска под вопросами отвлекала бы от единственного, что сейчас важно
  if (hrQuiz) {
    body.appendChild(quizBox(data));
    return;
  }
  if (data.job && data.job.code) body.appendChild(myJobBox(data.job));
  body.appendChild(boardBox(data));
  body.appendChild(rulesBox(data));
}

function hrHint(data) {
  if (data.job && data.job.code) {
    return "Ты уже работаешь. Работа одна на бойца.";
  }
  const open = (data.vacancies || []).filter((one) => one.open).length;
  if (!open) return "Подходящих мест сейчас нет. Загляни позже.";
  return (
    "Открыто мест: " + open + ". С улицы берут по тесту, остальных — "
    + "по диплому и стажу."
  );
}

/** Своя работа: часы за неделю и когда платят. */
function myJobBox(job) {
  const box = document.createElement("section");
  box.className = "job";

  const head = document.createElement("div");
  head.className = "job-head";
  const title = document.createElement("span");
  title.className = "job-title";
  title.textContent = job.emoji + " " + job.title;
  const where = document.createElement("span");
  where.className = "job-where";
  where.textContent = job.place_title;
  head.append(title, where);
  box.appendChild(head);

  box.appendChild(hoursBar(job));

  const pay = document.createElement("p");
  pay.className = "job-pay";
  pay.textContent =
    "Жалованье " + num(job.salary) + " 💰 в неделю · сейчас набежало "
    + num(job.payout) + " 💰 · выплата " + job.payday;
  box.appendChild(pay);

  const extra = overtimeLine(job);
  if (extra) box.appendChild(extra);

  if (!job.safe) {
    const warn = document.createElement("p");
    warn.className = "job-warn";
    warn.textContent =
      "Меньше половины нормы — уволят в понедельник. Нужно отработать "
      + job.keep_hours + " ч.";
    box.appendChild(warn);
  }

  box.appendChild(
    button("Уйти с работы", {
      secondary: true,
      onClick: () => askQuit(job),
    })
  );
  return box;
}

/** Строка про переработку. Пусто — неделя в норму уложилась.
 *
 * Считает её сервер: сколько часов сверх нормы и сколько за них
 * доплатят. Страница только пишет — делить жалованье на часы в двух
 * местах значило бы однажды разойтись с кассой.
 */
function overtimeLine(job) {
  if (!job.overtime) return null;
  const row = document.createElement("p");
  row.className = "job-extra";
  row.textContent =
    "Сверхурочные: " + job.overtime + " ч сверх нормы по " +
    num(job.hour_rate) + " 💰 — это " + num(job.overtime_pay) + " 💰 сверху";
  return row;
}

function hoursBar(job) {
  const box = document.createElement("div");
  box.className = "hours";
  const line = document.createElement("div");
  line.className = "hours-line";
  const fill = document.createElement("div");
  fill.className = "hours-fill" + (job.safe ? "" : " short");
  fill.style.width = job.percent + "%";
  line.appendChild(fill);
  const text = document.createElement("div");
  text.className = "hours-text";
  text.textContent =
    "Отработано " + job.worked + " из " + job.hours + " ч за неделю";
  box.append(line, text);
  return box;
}

function askQuit(job) {
  // Уход стоит недели без этого места: спрашиваем до, а не после
  popup(
    "Уйти с работы",
    "Место освободится, а подать на него снова можно будет через неделю. "
      + "Заработанное за эту неделю выплатят сразу."
  );
  hrAction({ action: "quit" });
}

/** Доска вакансий: пять мест города. */
function boardBox(data) {
  const box = document.createElement("section");
  box.className = "board";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Вакансии города";
  box.appendChild(head);
  (data.vacancies || []).forEach((one) => box.appendChild(vacancyCard(one, data)));
  return box;
}

function vacancyCard(one, data) {
  const box = document.createElement("article");
  box.className =
    "vacancy" + (one.mine ? " mine" : "") + (one.taken && !one.mine ? " taken" : "");

  const head = document.createElement("div");
  head.className = "vacancy-head";
  const title = document.createElement("span");
  title.className = "vacancy-title";
  title.textContent = one.emoji + " " + one.title;
  const pay = document.createElement("span");
  pay.className = "vacancy-pay";
  pay.textContent = num(one.salary) + " 💰/нед";
  head.append(title, pay);
  box.appendChild(head);

  const facts = document.createElement("div");
  facts.className = "vacancy-facts";
  [
    ["Место", one.place_title],
    ["Норма", one.hours + " ч в неделю"],
    ["Образование", one.education],
    // Стаж спрашивают не везде: «без опыта» на каждой карточке было бы
    // шумом, а на местах под диплом он и есть главное условие
    ["Опыт", one.months ? one.months_text : ""],
    // Сколько кресел и сколько из них свободно. У мест с одним креслом
    // строка не нужна: «1 место, свободно 1» ничего не добавляет
    [
      "Мест",
      one.seats > 1
        ? one.seats + ", свободно " + one.free_seats
        : "",
    ],
  ].filter(([, value]) => value).forEach(([name, value]) => {
    const row = document.createElement("div");
    row.className = "vacancy-fact";
    const left = document.createElement("span");
    left.textContent = name;
    const right = document.createElement("span");
    right.textContent = value;
    row.append(left, right);
    facts.appendChild(row);
  });
  box.appendChild(facts);

  if (one.note) {
    const note = document.createElement("p");
    note.className = "vacancy-note";
    note.textContent = one.note;
    box.appendChild(note);
  }

  box.appendChild(vacancyButton(one, data));
  return box;
}

function vacancyButton(one, data) {
  if (one.mine) {
    const said = document.createElement("p");
    said.className = "vacancy-state";
    said.textContent = "Здесь работаешь ты.";
    return said;
  }
  if (one.taken) {
    const said = document.createElement("p");
    said.className = "vacancy-state";
    said.textContent =
      (one.seats > 1 ? "Все места заняты: " : "Занято: ") + one.taken_by + ".";
    return said;
  }
  // Нет диплома или стажа — говорим чего именно, а не прячем кнопку:
  // человек должен понимать, куда ему идти доучиваться
  if (one.lacks) {
    const said = document.createElement("p");
    said.className = "vacancy-state";
    said.textContent = one.lacks;
    return said;
  }
  if (one.blocked) {
    const said = document.createElement("p");
    said.className = "vacancy-state";
    said.textContent =
      blockWhy(one.block_reason) + " Снова можно через " + one.block_days + " дн.";
    return said;
  }
  const busy = Boolean(data.job && data.job.code);
  // Где тест есть — сперва вопросы; где его нет, дверь закрыта дипломом,
  // и экзамен по ней уже сдан в училище: берут сразу
  return button(one.has_quiz ? "Подать заявку" : "Устроиться", {
    disabled: busy,
    hint: "У тебя уже есть работа. Работа одна на бойца.",
    onClick: () =>
      hrAction(
        one.has_quiz
          ? { action: "quiz", code: one.code }
          : { action: "apply", code: one.code, answers: [] }
      ),
  });
}

function blockWhy(reason) {
  if (reason === "test") return "Тест сюда ты уже провалил.";
  if (reason === "fired") return "Отсюда тебя уволили.";
  if (reason === "quit") return "Отсюда ты ушёл сам.";
  return "Сюда сейчас нельзя.";
}

function rulesBox(data) {
  const box = document.createElement("section");
  box.className = "day-prices";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Как это устроено";
  box.appendChild(head);
  [
    ["Тест", data.questions + " вопросов, нужно " + data.pass_percent + "%"],
    ["Диплом", "на места под диплом теста нет: его сдали в училище"],
    ["Опыт", "считается по всем местам и остаётся при уходе"],
    ["Смена", data.shift_hours + " ч, не больше " + data.day_hours + " ч в сутки"],
    ["Выплата", "в понедельник в 9:00 по Москве"],
    ["Мало часов", "меньше половины нормы — увольнение"],
    ["После отказа", "заявка снова через " + data.cooldown_days + " дн."],
  ].forEach(([name, value]) => {
    const line = document.createElement("div");
    line.className = "day-price";
    const left = document.createElement("span");
    left.className = "day-price-number";
    left.textContent = name;
    const right = document.createElement("span");
    right.className = "day-price-value";
    right.textContent = value;
    line.append(left, right);
    box.appendChild(line);
  });
  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = data.note;
  box.appendChild(note);
  return box;
}

// ---------- мини-тест ----------

function quizBox(data) {
  const box = document.createElement("section");
  box.className = "quiz";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Тест на место";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    "Пять вопросов, ответить верно надо на " + data.pass_percent
    + "%. Ошибиться можно один раз.";
  box.appendChild(note);

  hrQuiz.questions.forEach((question, index) => {
    box.appendChild(questionCard(question, index));
  });

  const row = document.createElement("div");
  row.className = "quiz-buttons";
  row.appendChild(
    button("Ответить", {
      disabled: hrQuiz.chosen.filter((one) => one !== undefined).length
        < hrQuiz.questions.length,
      hint: "Ответь на все вопросы.",
      onClick: () =>
        hrAction({
          action: "apply",
          code: hrQuiz.code,
          answers: hrQuiz.chosen,
        }),
    })
  );
  row.appendChild(
    button("Передумал", {
      secondary: true,
      onClick: () => {
        hrQuiz = null;
        renderHr(hrData);
      },
    })
  );
  box.appendChild(row);
  return box;
}

function questionCard(question, index) {
  const box = document.createElement("div");
  box.className = "question";
  const text = document.createElement("div");
  text.className = "question-text";
  text.textContent = index + 1 + ". " + question.text;
  box.appendChild(text);

  question.options.forEach((option, at) => {
    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "answer" + (hrQuiz.chosen[index] === at ? " on" : "");
    pick.textContent = option;
    pick.addEventListener("click", () => {
      hrQuiz.chosen[index] = at;
      renderHr(hrData);
    });
    box.appendChild(pick);
  });
  return box;
}

// ---------- рабочее место ----------

let workData = null;
let workBusy = false;
let workTimer = null;

async function loadWork() {
  try {
    const response = await fetch("api/work", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("work-note").textContent = "Сюда не попасть.";
      return;
    }
    renderWork(await response.json());
  } catch (error) {
    el("work-note").textContent = error.message;
  }
}

async function workAction(payload) {
  if (workBusy) return;
  workBusy = true;
  try {
    const response = await fetch("api/work", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Работа", data.error || "Не получилось.");
      await loadWork();
      return;
    }
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderWork(data);
    if (data.said) popup("Работа", data.said);
  } catch (error) {
    popup("Работа", "Сервер не ответил.");
  } finally {
    workBusy = false;
  }
}

function renderWork(data) {
  workData = data;
  el("work-title").textContent = data.job.code
    ? data.job.emoji + " " + data.job.title
    : "💼 Работа";
  el("work-note").textContent = data.said || data.note;

  const body = el("work-body");
  body.textContent = "";

  if (data.shift && data.shift.seconds_left) {
    body.appendChild(shiftBox(data));
    startWorkClock();
    return;
  }
  stopWorkClock();
  if (!data.job.code) {
    body.appendChild(strangerBox(data));
    return;
  }
  body.appendChild(hoursBar(data.job));
  body.appendChild(dayBox(data));
  body.appendChild(payBox(data.job));
}

/** Кнопки места: устроиться тут же или подать заявку на кресло.
 *
 * Кресло начальника не занимают — на него подают заявку, а сажает мэр
 * и сам называет жалованье из вилки. Поэтому у такого места кнопка
 * другая, и отменить её можно тем же нажатием.
 */
function houseHire(one) {
  if (!one.at_house || one.mine) return null;
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (one.appointed) {
    buttons.appendChild(
      button(one.bid ? "Отозвать заявку" : "Подать заявку", {
        disabled: !one.can_bid && !one.bid,
        hint: one.lacks || "Сюда не подают.",
        onClick: () => workAction({
          action: one.bid ? "unbid" : "bid", job: one.code,
        }),
      })
    );
    return buttons;
  }
  buttons.appendChild(
    button("Устроиться", {
      disabled: !one.can_take,
      hint: one.lacks
        || (one.limited && !one.free_seats ? "Мест нет." : "Работа одна на бойца."),
      onClick: () => workAction({ action: "hire", job: one.code }),
    })
  );
  return buttons;
}

/** Идёт смена: часы тикают на странице, а время считает сервер. */
function shiftBox(data) {
  const box = document.createElement("section");
  box.className = "shift";
  const head = document.createElement("div");
  head.className = "shift-head";
  head.textContent = "Смена идёт";
  const clock = document.createElement("div");
  clock.className = "shift-clock";
  clock.id = "work-clock";
  box.append(head, clock);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    "Часы уже засчитаны. Из дома не выйти, пока смена не кончится — "
    + "ты на работе.";
  box.appendChild(note);
  return box;
}

function startWorkClock() {
  stopWorkClock();
  workTimer = setInterval(tickWork, 1000);
  tickWork();
}

function stopWorkClock() {
  if (workTimer) clearInterval(workTimer);
  workTimer = null;
}

function tickWork() {
  const shown = el("work-clock");
  if (!shown || !workData || !workData.shift) return;
  const left = Math.max(
    0,
    workData.shift.until - Math.floor(Date.now() / 1000)
  );
  if (!left) {
    stopWorkClock();
    loadWork();
    return;
  }
  shown.textContent = "Осталось " + fullClock(left);
}

function dayBox(data) {
  const box = document.createElement("section");
  box.className = "shift";
  const head = document.createElement("div");
  head.className = "shift-head";
  head.textContent =
    "Сегодня отработано " + data.job.today + " из " + data.job.day_hours + " ч";
  box.appendChild(head);

  box.appendChild(
    button("Начать работать · " + data.shift_hours + " ч", {
      disabled: !data.can_start,
      hint: "На сегодня хватит: в сутки работают "
        + data.job.day_hours + " часа.",
      onClick: () => workAction({ action: "start" }),
    })
  );
  return box;
}

function payBox(job) {
  const box = document.createElement("div");
  const line = document.createElement("p");
  line.className = "job-pay";
  line.textContent =
    "Набежало " + num(job.payout) + " 💰 · выплата " + job.payday
    + " на счёт в банке";
  box.appendChild(line);
  const extra = overtimeLine(job);
  if (extra) box.appendChild(extra);
  return box;
}

/** Чужое рабочее место: что тут вообще работают.
 *
 * Мест в доме бывает несколько — в банке три, — и перечисляем все: за
 * любым из них идти в одну и ту же дверь, но знать о них надо.
 */
function strangerBox(data) {
  const box = document.createElement("section");
  box.className = "offer";
  const here = data.vacancies || [];
  if (!here.length) return box;

  here.forEach((one) => {
    const head = document.createElement("h2");
    head.className = "shelf-head";
    head.textContent = one.emoji + " " + one.title;
    box.appendChild(head);

    const facts = document.createElement("div");
    facts.className = "vacancy-facts";
    [
      ["Жалованье", one.pay_text + " в неделю"],
      ["Норма", one.hours + " ч в неделю"],
      ["Образование", one.needs ? one.education : ""],
      ["Опыт", one.months ? one.months_text : ""],
      ["Мест", one.limited ? one.seats + ", занято " + one.taken_seats : "без счёта"],
      ["Работают", one.taken_by || ""],
    ].filter(([, value]) => value).forEach(([name, value]) => {
      const row = document.createElement("div");
      row.className = "vacancy-fact";
      const left = document.createElement("span");
      left.textContent = name;
      const right = document.createElement("span");
      right.textContent = value;
      row.append(left, right);
      facts.appendChild(row);
    });
    box.appendChild(facts);
    const buttons = houseHire(one);
    if (buttons) box.appendChild(buttons);
    if (one.lacks) {
      const why = document.createElement("p");
      why.className = "screen-note";
      why.textContent = one.lacks;
      box.appendChild(why);
    }
  });

  // Где берут: в доме или в агентстве — у разных мест по-разному, и
  // сказать это надо один раз на весь экран
  const note = document.createElement("p");
  note.className = "screen-note";
  const agency = here.filter((one) => !one.at_house).length;
  note.textContent = agency
    ? (agency > 1
        ? "Эти места занимают в HR-агентстве, а не здесь."
        : "Это место занимают в HR-агентстве, а не здесь.")
    : "Сюда берут на месте: диплом заменяет тест агентства.";
  box.appendChild(note);
  return box;
}

// ---------- вход на работу из своего дома ----------
//
// Кнопка живёт в шапке того экрана, который открыт: у зала свой экран, у
// клуба свой, а у бара — этот же. Рисовать её в каждом экране отдельно
// значило бы пять раз одно и то же, поэтому она одна и вешается на ту
// шапку, что сейчас на виду.

function paintWorkEntry(screen) {
  // Снимаем только свою кнопку: у «Рейда» тот же класс вида, и раньше
  // этот обход уносил и её. Пока обе рисовались подряд, это сходило, но
  // теперь кнопку работы перерисовывает и вид изнутри — а рейд ему
  // перерисовывать нечем
  document
    .querySelectorAll(".work-entry:not(.raid-entry)")
    .forEach((one) => one.remove());
  if (screen === "work" || screen === "hr") return;
  // Справочная — не дом, в неё не приходят ногами: её открывает кнопка
  // внизу, и стоять в ней нельзя. Кнопка «Работа» означает «ты сейчас
  // на своём рабочем месте», и в справочной она говорила неправду —
  // боец читал рейтинг, а над рейтингом висела чужая смена
  if (screen === "club" && clubHouse === "info") return;
  if (!cardData || !cardData.work || !cardData.work.here) return;
  // Место кнопки — поверх вида изнутри, в правом верхнем углу: это про
  // сам дом, а не про экран, и читается она там как вывеска над
  // прилавком. «Рейд» при этом остаётся под картинкой, в шапке: два
  // дела одного дома не должны слипаться в один угол.
  // Вида может и не быть — дом без картинки или упавший файл, — и тогда
  // кнопка возвращается в шапку: висеть ей больше негде
  const art = el(screen + "-interior");
  const over = Boolean(art) && !art.classList.contains("hidden");
  const host = over
    ? art
    : el(screen) && el(screen).querySelector(".screen-head");
  if (!host) return;

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className =
    "work-entry" + (over ? " on-art" : "") +
    (cardData.work.on_shift ? " on" : "");
  btn.textContent = cardData.work.on_shift ? "🕗 Смена" : "💼 Работа";
  btn.addEventListener("click", () => showTab("work"));
  host.appendChild(btn);
}

/** Кнопка «Рейд» в шапке дома, в котором идёт рейд.

 * Дверь дома открывает первую его услугу, и это не всегда рейд: в
 * казино она ведёт в игорный зал, на полигоне — на занятия кадетов.
 * Кнопка — тот же приём, которым в казино открывают работу: дом один,
 * дел в нём два.
 *
 * В казино она ещё и переключатель: нажата — рейд, отжата — зал.
 * Вкладок «Рейд / Зал» рядом с ней больше нет — два способа сделать
 * одно и то же человек читает как два разных дела.
 */
function paintRaidEntry(screen) {
  document.querySelectorAll(".raid-entry").forEach((one) => one.remove());
  // Справочная — не дом, и кнопки дома ей не положены, ровно как
  // «Работа». Над её меню вообще ничего нет: там подложка, а шапка
  // уехала целиком — кнопка в ней осталась бы невидимой и
  // ненажимаемой, что хуже, чем её отсутствие
  if (screen === "club" && clubHouse === "info") return;
  if (!inRaidHouse()) return;
  const head = el(screen) && el(screen).querySelector(".screen-head");
  if (!head) return;

  // Рейд уже открыт — кнопка горит, как «Смена» у работы. Гасить её на
  // этом экране значило бы делать шапку в казино не такой, как на
  // полигоне, а однообразие тут и есть смысл кнопки
  const here = screen === "club" && clubSection === "raid";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "work-entry raid-entry" + (here ? " on" : "");
  btn.textContent = "🎖 Рейд";
  btn.addEventListener("click", () => {
    // Нажата — возвращаемся к главному делу дома: в казино это зал, в
    // части работа. Дом, в котором кроме рейда ничего нет, остаётся
    // на рейде: возвращаться там некуда
    const first = ((myPlace && myPlace.services) || [])[0];
    const back = here && first !== "raid" ? HOUSE_SCREENS[first] : null;
    if (back) {
      back(myPlace);
      return;
    }
    openRaidHouse(myPlace && myPlace.code);
  });
  head.appendChild(btn);
}

// ---------- документы бойца ----------
//
// Раздел заведён под то, что будет копиться: полис первый, за ним пойдут
// права из автошколы и всё прочее, что выдают конторы города. Поэтому
// рисуется список, а не «полис в карточке»: вёрстка одна на все бланки, и
// про число документов она ничего не знает.

const HERO_TABS = [
  ["stats", "Характеристики"],
  ["quests", "Квесты"],
  ["papers", "Документы"],
  // Отряд пока пустой у всех, но раздел стоит в ряду: по нему видно,
  // что отряд вообще бывает. Прятать до первого бойца значило бы
  // открыть его однажды без предупреждения
  ["squad", "Отряды"],
];
let heroTab = "stats";

function pickHeroTab(name) {
  heroTab = name;
  HERO_TABS.forEach(([code]) => {
    el("hero-" + code).classList.toggle("hidden", code !== name);
  });
  // Журнал заданий перечитываем при каждом заходе: бармен мог принять
  // работу, пока вкладка была закрыта
  if (name === "quests") loadQuests();
  // Отряд — тем же правилом: боец мог выйти из больницы или вырасти,
  // пока игрок смотрел на себя
  if (name === "squad") loadSquad();
  paintHeroTabs();
}

/** Кнопка в ряду под бойцом. Одна вёрстка на все четыре.
 *
 * `dot` — точка сбоку: есть что забрать. Больше на этих кнопках ничего
 * не пишется: слово в ряд читается с одного взгляда, а значки и
 * счётчики рядом с ними превращали ряд в разные надписи.
 */
function heroAct(label, on, onClick, dot) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "hero-act" + (on ? " on" : "");
  const text = document.createElement("span");
  text.className = "hero-act-text";
  text.textContent = label;
  btn.appendChild(text);
  if (dot) {
    const tag = document.createElement("span");
    tag.className = "hero-act-mark dot";
    btn.appendChild(tag);
  }
  btn.addEventListener("click", () => {
    haptic((feedback) => feedback.selectionChanged());
    onClick();
  });
  return btn;
}

function paintHeroTabs() {
  const tabs = el("hero-tabs");
  tabs.textContent = "";
  HERO_TABS.forEach(([code, label]) => {
    tabs.appendChild(heroAct(label, heroTab === code, () => pickHeroTab(code)));
  });
  // Наград в этом ряду больше нет: они не раздел, а окно, и среди
  // вкладок читались пятым разделом, который ничего не переключает.
  // Их значок стоит в ряду с рейтингом — см. `dressDaily`
  //
  // Четвёртая кнопка в ряд не встаёт: «Характеристики» обрезались бы
  // многоточием. Четыре — складываем в два этажа по две
  tabs.classList.toggle("folded", tabs.children.length > 3);
}

let papers = [];

function renderPapers(card) {
  // Документы приходят только на своей карточке: полис с чужим именем и
  // сроком — не то, что показывают сопернику
  papers = (card.is_self && card.documents) || [];
  const list = el("papers-list");
  list.textContent = "";
  papers.forEach((paper) => list.appendChild(paperCard(paper)));
  el("papers-note").textContent = papers.length
    ? ""
    : "Пока ни одного документа. Полис страхования жизни и здоровья "
      + "оформляют в страховой компании.";
  // Вкладки прячем на чужой карточке целиком: там второй раздел пустой
  // всегда, и вкладка без содержимого — это обещание, которого не будет
  el("hero-tabs").classList.toggle("hidden", !card.is_self);
  if (!card.is_self) pickHeroTab("stats");
  else paintHeroTabs();
}

/** Бланк документа: заголовок, поля и что он даёт. */
function paperCard(paper, bare) {
  const box = document.createElement("article");
  box.className = "paper" + (paper.active ? "" : " stale");

  const head = document.createElement("header");
  head.className = "paper-head";
  const title = document.createElement("h3");
  title.className = "paper-title";
  title.textContent = paper.emoji + " " + paper.title;
  const state = document.createElement("span");
  state.className = "paper-state";
  // Бланк говорит о себе сам: у карты вместо «срок вышел» стоит «не
  // обслуживается» — срока у неё нет вовсе, она бессрочна
  state.textContent = paper.state || (paper.active ? "Действует" : "Срок вышел");
  head.append(title, state);
  box.appendChild(head);

  const issuer = document.createElement("p");
  issuer.className = "paper-issuer";
  // Контора, номер и по какому праву документ на руках. Номер есть не у
  // всякого бланка: абонемент заводят на входе, а не выписывают, и
  // «№ » с пустотой после него выглядело бы потерянным полем
  issuer.textContent = [
    paper.issuer,
    paper.number ? "№ " + paper.number : "",
    paper.ground,
  ].filter(Boolean).join(" · ");
  box.appendChild(issuer);

  // Подписи полей приходят с сервером, а не зашиты здесь: у полиса
  // «Застрахован», у абонемента «Владелец», и бланк один на оба
  box.appendChild(
    paperRows([
      [paper.holder_title || "Застрахован", paper.holder],
      [paper.period_title || "Период страхования", paper.period],
      ["Покрытие", paper.covers],
    ])
  );

  const gives = document.createElement("ul");
  gives.className = "paper-gives";
  paper.gives.forEach((line) => {
    const li = document.createElement("li");
    li.textContent = line;
    gives.appendChild(li);
  });
  box.appendChild(gives);

  if (paper.note) {
    const note = document.createElement("p");
    note.className = "paper-note";
    note.textContent = paper.note;
    box.appendChild(note);
  }

  // Полис просрочен — на бланке об этом сказано словами, а не только
  // серым цветом: цвет на светлой теме читается хуже, чем кажется
  if (!paper.active) {
    const dead = document.createElement("p");
    dead.className = "paper-dead";
    dead.textContent =
      "Срок вышел " + paper.until + ". Продлить можно в страховой компании.";
    box.appendChild(dead);
  }

  // На экране страховой бланк показывают вместе с кнопками; в документах
  // он сам по себе, и переключатель продления — единственное, что с ним
  // делают, не выходя из карточки. У полиса подписки переключать нечего:
  // им распоряжается не боец, а срок его PRO.
  //
  // И то и другое — дело полиса. Раньше условие стояло на одном
  // `switchable`, а его нет ни у абонемента, ни у карты, ни у прав: всем
  // троим бланк обещал подписку, которая их не держит, а правам ещё и
  // «до » с пустотой вместо срока
  if (!bare && paper.kind === "insurance") {
    box.appendChild(paper.switchable ? renewSwitch(paper) : proHeldNote(paper));
  }
  return box;
}

/** Полис держит подписка: сказать это словами вместо переключателя. */
function proHeldNote(paper) {
  const said = document.createElement("p");
  said.className = "paper-held";
  said.textContent =
    "👑 Полис держит подписка PREMIUM — до " + paper.until
    + ". Оформлять и продлевать его не нужно.";
  return said;
}

function paperRows(pairs) {
  const list = document.createElement("ul");
  list.className = "rows paper-rows";
  // Пустое поле — это не поле: у диплома нет покрытия, и строка
  // «Покрытие» с пустотой после неё выглядела бы потерянной
  pairs
    .filter(([, value]) => value)
    .forEach(([label, value]) => list.appendChild(row(label, value)));
  return list;
}

/** Автопродление: одна кнопка, и она же говорит текущее состояние. */
function renewSwitch(paper) {
  const box = document.createElement("div");
  box.className = "paper-renew";
  const said = document.createElement("span");
  said.className = "paper-renew-state";
  said.textContent = paper.auto_renew
    ? "🔄 Автопродление включено"
    : "⏹ Автопродление выключено";
  box.appendChild(said);
  box.appendChild(
    button(paper.auto_renew ? "Отключить" : "Включить", {
      secondary: paper.auto_renew,
      onClick: () => policyAction({ action: "renew", on: !paper.auto_renew }),
    })
  );
  return box;
}

// ---------- отряд ----------
//
// Шесть бойцов, которых игрок нанял в школе. Вкладка стоит в карточке,
// а не в школе, по той же причине, по какой там стоит рюкзак: отряд
// боец носит с собой, и смотрят на него не только там, где нанимали.
//
// Карточку бойца рисует тот же `fighterCard`, что и карточку человека:
// боец для сервера — такой же боец, и вёрстка у них одна. Своя была бы
// копией, которая отстаёт на одну правку.

let squadData = null;

/** Звёздность значками: три звезды — это ⭐⭐⭐, а не «3⭐».
 *
 * Пустых звёзд не рисуем: значка пустой звезды в наборе нет, а рисовать
 * её чем-то похожим значило бы выдумывать знак, которого игрок больше
 * нигде не встретит. Поэтому звёздность читается по длине ряда.
 */
function starMark(count) {
  return "⭐".repeat(Math.max(0, Math.min(5, Number(count) || 0)));
}

async function loadSquad() {
  try {
    const response = await fetch("api/squad", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Отряд не отвечает.");
    renderSquad(await response.json());
  } catch (error) {
    el("squad-note").textContent = error.message;
  }
}

async function squadAction(payload) {
  try {
    const data = await post("api/squad", payload);
    haptic((feedback) => feedback.impactOccurred("light"));
    if (data.card) render(data.card, true);
    renderSquad(data);
  } catch (error) {
    popup("Отряд", error.message);
    await loadSquad();
  }
}

function renderSquad(data) {
  squadData = data;
  const note = el("squad-note");
  if (note) note.textContent = data.said || data.note || "";
  const list = el("squad-list");
  if (!list) return;
  list.textContent = "";
  (data.rows || []).forEach((one) => list.appendChild(squadRow(one)));
  const count = el("squad-count");
  if (count) {
    const rows = data.rows || [];
    const going = rows.filter((one) => one.in_party).length;
    // Сколько идёт в бой — рядом с размером отряда: взятых бывает до
    // шести, и считать их по строкам перед каждым боем незачем
    count.textContent =
      rows.length
      + " из "
      + (data.limit || 6)
      + (going ? " · в бой идут " + going : "");
  }
}

/** Боец строкой: лицо, имя, класс и то, где он сейчас. */
function squadRow(one) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = "squad-row" + (one.state === "hospital" ? " hurt" : "");
  row.addEventListener("click", () => openFighter(one.id));

  const pic = document.createElement("img");
  pic.className = "squad-face";
  pic.alt = "";
  pic.loading = "lazy";
  pic.decoding = "async";
  // Лицо не приехало — остаётся значок класса: по нему боец всё равно
  // отличим от соседа, а пустая рамка не отличима ни от чего
  pic.addEventListener("error", () => {
    const mark = document.createElement("span");
    mark.className = "squad-face emoji";
    mark.textContent = one.class_emoji;
    pic.replaceWith(mark);
  });
  pic.src = one.face;
  row.appendChild(pic);

  const body = document.createElement("span");
  body.className = "squad-body";
  const name = document.createElement("span");
  name.className = "squad-name";
  name.textContent = one.name + " [" + one.level + "]";
  const said = document.createElement("span");
  said.className = "squad-said";
  // Кто идёт в бой — видно из списка, а не только из карточки: выбор
  // один на отряд, и искать его по шести карточкам пришлось бы каждый
  // раз перед боем
  said.textContent =
    one.class_emoji
    + " "
    + one.class_title
    + " · "
    + (one.in_party ? "Идёт в бой" : one.state_text);
  body.append(name, said);
  row.appendChild(body);

  // Приём пятизвёздочного: его видно в списке, а не только в
  // карточке. Отряд собирают перед боем и сравнивают бойцов здесь же —
  // ходить за этим в шесть карточек пришлось бы каждый раз
  if (one.trick) {
    said.textContent += " · " + one.trick.icon + " " + one.trick.title;
  }

  const stars = document.createElement("span");
  stars.className = "squad-stars";
  stars.textContent = starMark(one.stars);
  row.appendChild(stars);
  return row;
}

/** Карточка бойца: та же, что у человека, плюс кнопки хозяина. */
async function openFighter(npcId) {
  openSheet("Боец отряда", "");
  try {
    const data = await post("api/squad", { action: "open", npc: npcId });
    const card = data.fighter;
    el("sheet-title").textContent =
      card.name + " [" + card.level + "] " + starMark(card.stars);
    el("sheet-note").textContent =
      card.fclass.emoji + " " + card.fclass.title + " · " + card.state_text
      + (card.trick ? " · " + card.trick.icon + " " + card.trick.title : "");
    const list = el("sheet-list");
    list.textContent = "";
    list.appendChild(fighterCard(card));
    list.appendChild(fighterActions(card));
  } catch (error) {
    el("sheet-note").textContent = error.message;
  }
}

/** Что хозяин может сделать с этим бойцом прямо сейчас. */
function fighterActions(card) {
  const row = document.createElement("div");
  row.className = "sheet-actions";
  if (card.state === "hospital") {
    row.appendChild(
      button("Забрать из больницы", {
        onClick: () => {
          el("sheet").classList.add("hidden");
          squadAction({ action: "discharge", npc: card.user_id });
        },
      })
    );
  }
  // В бой за хозяином идёт один боец, и выбирают его здесь: в клубе и
  // в подвале выбирать уже поздно — состав собирают кнопками в чате.
  // Занятому этой кнопки не показываем: он на точке или в больнице, и
  // отказ после нажатия сказал бы то же самое, но позже
  if (card.state === "free") {
    row.appendChild(
      button(card.in_party ? "Оставить дома" : "Взять в бой", {
        neon: !card.in_party,
        secondary: !!card.in_party,
        onClick: () => {
          el("sheet").classList.add("hidden");
          squadAction({
            action: card.in_party ? "leave_behind" : "take_along",
            npc: card.user_id,
          });
        },
      })
    );
  }
  // Вещи бойца — своим экраном: оружие ему выдаёт хозяин из своего
  // рюкзака, и до этой кнопки отдать бойцу что-либо было нечем вовсе
  row.appendChild(
    // Имя с уточнением: внизу экрана уже есть вкладка «🎒 Инвентарь»,
    // и две одинаковые кнопки на одной странице читались бы как одна
    button("Инвентарь бойца", {
      secondary: true,
      onClick: () => openFighterGear(card.user_id, card.name),
    })
  );
  row.appendChild(
    button("Уволить", {
      secondary: true,
      onClick: async () => {
        // Спрашиваем до того, как уволить: вернуть бойца нельзя, а
        // нажать мимо — можно
        const ok = await confirmAction(
          "Уволить " + card.name + "? Вещи вернутся в рюкзак, а сам боец "
            + "пропадёт из города — вернуть его будет нельзя."
        );
        if (!ok) return;
        el("sheet").classList.add("hidden");
        squadAction({ action: "dismiss", npc: card.user_id });
      },
    })
  );
  return row;
}

// ---------- вещи бойца отряда ----------
//
// Три полки на одном экране: что на бойце, что у него в рюкзаке и что
// можно выдать из своего. Своя мерка требований тут не годится — все
// три полки показывают требования по бойцу, потому что хозяину важно
// одно: наденет ли это он. Владения у бойца не спрашивают вовсе, а
// уровень и статы спрашивают, и красным в строках бывают ровно они.

let gearBusy = false;

async function openFighterGear(npcId, name) {
  openSheet("Вещи · " + (name || "боец"), "");
  await drawFighterGear(npcId);
}

async function drawFighterGear(npcId, said) {
  try {
    const data = await post("api/squad", { action: "gear", npc: npcId });
    renderFighterGear(data.gear, said);
  } catch (error) {
    el("sheet-note").textContent = error.message;
  }
}

async function fighterGearAction(npcId, payload, said) {
  if (gearBusy) return;
  gearBusy = true;
  try {
    const data = await post("api/squad", { ...payload, npc: npcId });
    renderFighterGear(data.gear, said);
    // Карточка хозяина изменилась тоже: вещь ушла из его рюкзака
    refresh();
  } catch (error) {
    el("sheet-note").textContent = error.message;
  } finally {
    gearBusy = false;
  }
}

/** Кнопки надевания на бойца — по одной на каждую руку, которую вещь берёт.
 *
 * Руки у вещи перечислены в её же строке (`item.slots`), и кнопок
 * столько же: нож берут и в основную, и во вторую, щит только во
 * вторую, двуручное — только в основную. Одна кнопка без слота
 * отправляла бы вещь всегда в первую руку, и вторая рука бойца была
 * недостижима вовсе — ровно этим экран и был сломан.
 *
 * Названия те же, что на своей карточке: «Надеть» и «Во вторую руку».
 * Иначе одно и то же действие читалось бы в двух местах по-разному.
 */
function wearButtons(npcId, item, first, rings) {
  const wear = (slot) =>
    fighterGearAction(
      npcId,
      { action: "wear", item_id: item.id, slot: slot },
      "«" + item.title + "» на бойце."
    );
  if (item.shape === "ring") {
    // У кольца клеток три, и они равноправны: кнопка одна, а клетку
    // выбирают в окне — там видно, какая свободна и какую кольцо
    // сменит. На своей карточке это сделано так же, и окно то же
    return [
      button(first, {
        disabled: !item.can_equip,
        hint: blockedHint(item) || "Бойцу это пока не по плечу.",
        onClick: () =>
          pickRingCell(rings, item, (slot) => {
            // Окно выбора заняло тот же лист, что и вещи бойца:
            // возвращаем лист на место, а вещи перерисует действие
            el("sheet").classList.remove("middle");
            wear(slot);
          }),
      }),
    ];
  }
  const hands = item.slots && item.slots.length ? item.slots : [{ slot: null }];
  return hands.map((hand, index) =>
    button(index === 0 ? first : "Во вторую руку", {
      secondary: index > 0,
      disabled: !item.can_equip,
      hint: blockedHint(item) || "Бойцу это пока не по плечу.",
      onClick: () => wear(hand.slot),
    })
  );
}

function renderFighterGear(gear, said) {
  if (!gear) return;
  el("sheet-title").textContent = "Вещи · " + gear.name + " [" + gear.level + "]";
  el("sheet-note").textContent = said || gear.state_text || "";
  const list = el("sheet-list");
  list.textContent = "";

  const shelves = [
    {
      title: "На бойце",
      rows: gear.worn,
      empty: "Боец пока ни во что не одет.",
      act: (item) => [
        button("Снять", {
          secondary: true,
          onClick: () =>
            fighterGearAction(
              gear.npc,
              { action: "strip", slot: item.slot },
              "«" + item.title + "» снята — лежит у бойца."
            ),
        }),
      ],
    },
    {
      title: "В рюкзаке бойца",
      rows: gear.bag,
      empty: "",
      act: (item) => [
        ...wearButtons(gear.npc, item, "Надеть", gear.rings),
        button("Забрать", {
          secondary: true,
          onClick: () =>
            fighterGearAction(
              gear.npc,
              { action: "take_back", item_id: item.id },
              "«" + item.title + "» вернулась к тебе."
            ),
        }),
      ],
    },
    {
      title: "Твой рюкзак",
      rows: gear.mine,
      empty: "В твоём рюкзаке нечего выдать.",
      act: (item) => [
        // Одним нажатием: хозяин хочет видеть вещь на бойце, а не в
        // его рюкзаке. Не надевшаяся вещь остаётся у хозяина — откат
        // делает сервер
        ...wearButtons(gear.npc, item, "Надеть на бойца", gear.rings),
        button("Выдать", {
          secondary: true,
          onClick: () =>
            fighterGearAction(
              gear.npc,
              { action: "hand", item_id: item.id },
              "«" + item.title + "» в рюкзаке бойца."
            ),
        }),
      ],
    },
  ];

  shelves.forEach((shelf) => {
    const rows = shelf.rows || [];
    if (!rows.length && !shelf.empty) return;
    const head = document.createElement("div");
    head.className = "thing-label";
    head.textContent = shelf.title + (rows.length ? " · " + rows.length : "");
    list.appendChild(head);
    if (!rows.length) {
      const empty = document.createElement("div");
      empty.className = "squad-said";
      empty.textContent = shelf.empty;
      list.appendChild(empty);
      return;
    }
    rows.forEach((item) => {
      // Карточка без своих кнопок: вид вещи один на всю игру, а
      // кнопки у бойца свои
      const box = thingCard(item, 0, false, true);
      const buttons = document.createElement("div");
      buttons.className = "thing-buttons";
      shelf.act(item).forEach((one) => buttons.appendChild(one));
      const body = box.querySelector(".thing-body") || box;
      body.appendChild(buttons);
      // Почему кнопка погасла — строкой под ней: нажать погасшую
      // нельзя, и подсказка на ней осталась бы ненайденной
      const why = item.can_equip ? "" : blockedHint(item);
      if (why) {
        const locked = document.createElement("div");
        locked.className = "thing-blocked";
        locked.textContent = why;
        body.appendChild(locked);
      }
      list.appendChild(box);
    });
  });
}

// ---------- автобой ----------
//
// Одна кнопка на три боя — дуэль, рейд и групповой бой: ход в них
// устроен одинаково, и выключатель у него один. Стоит она рядом с
// «Вперёд!», на одном с ней уровне: автобой нажимает тот же ход,
// только за игрока, и место ему там же, где кнопке удара, — строкой
// ниже он читался бы как другое дело.
//
// Знаки на ней те же, что у всякого проигрывателя: треугольник —
// «пусть играет за меня», квадрат — «стоп, дальше сам». Знак говорит,
// что сделает нажатие, а строка под рядом — что происходит сейчас:
// включённый автобой надо не угадывать, а видеть. Кнопка удара может
// быть погасшей (ход ещё не собран), автобой — никогда: он собирает
// ход сам, и в этом вся его работа.
//
// Обе фигуры нарисованы, а не взяты эмодзи: ⏹ рисует система, и на
// телефоне он приходит то серым, то в рамке, то картинкой чужого
// цвета — на кнопке это читается как чужой значок, а не как «стоп».
//
// Числа в строке не придуманы: задержку присылает сервер
// (`auto_delay`), и поменяется она там — поменяется и здесь.

// Отсчёт автобоя живёт здесь, а не на сервере: ждать он обязан не
// «ход открылся», а «размен доигран», и это знает только экран. Сервер
// увидел бы ход открытым в тот миг, как сошёлся предыдущий, и ударил
// бы в середине анимации — кнопка «стоп» не успевала бы появиться.
//
// Ключ — это ход: опрос перерисовывает панель каждые две секунды, и
// без ключа отсчёт начинался бы заново на каждой перерисовке и не
// доходил до конца никогда. Отсчитанный ход помним тем же ключом с
// пустым таймером: второй раз за один ход автобой не просит.
let autoWait = null;

function autoLater(key, state, send) {
  if (!state || !state.auto || !key) {
    autoForget();
    return;
  }
  if (autoWait && autoWait.key === key) return;
  autoForget();
  const delay = Math.max(0, Number(state.auto_delay) || 0) * 1000;
  autoWait = {
    key,
    timer: setTimeout(() => {
      autoWait = { key, timer: null };
      send({ action: "auto_turn" });
    }, delay),
  };
}

function autoForget() {
  if (!autoWait) return;
  if (autoWait.timer) clearTimeout(autoWait.timer);
  autoWait = null;
}

function autoRow(go, state, send, key) {
  const box = document.createElement("div");
  box.className = "auto-row";
  const on = Boolean(state && state.auto);

  // Удар и автобой — одна строка: «Вперёд!» забирает её всю, автобою
  // хватает знака
  const row = document.createElement("div");
  row.className = "go-row";
  if (go) {
    go.classList.remove("wide");
    row.appendChild(go);
    // Ряд с кнопкой удара собирается ровно тогда, когда ход открыт и
    // досмотрен: сцена доиграла, панель перерисовалась. Отсюда и
    // начинается отсчёт автобоя
    autoLater(key, state, send);
  } else {
    // Ход уже сделан или ещё не наш: считать нечего, а выключатель
    // всё равно нужен — иначе автобой не выключить до конца боя
    autoForget();
  }

  const btn = document.createElement("button");
  btn.type = "button";
  row.appendChild(btn);
  box.appendChild(row);

  const said = document.createElement("div");
  said.className = "auto-said";
  box.appendChild(said);

  const delay = (state && state.auto_delay) || 0;
  let live = on;
  autoPaint(btn, said, live, delay);

  btn.addEventListener("click", () => {
    live = !live;
    // Нажатие видно сразу. Ответ сервера придёт перерисовкой, а она
    // ждёт конца анимации — кнопка, которая «нажмётся» через секунду
    // показа, читается как сломанная, и по ней жмут второй раз
    autoPaint(btn, said, live, delay);
    // Панель этого же хода перерисуется из того, что уже лежит в
    // памяти: пусть и она знает новое состояние, а не прежнее
    if (state) state.auto = live;
    // Снятый автобой гасит отсчёт тут же: ход, за который уже никто
    // не отвечает, бить за игрока нечем. Включённый отсчёта не
    // заводит — его заведёт перерисовка, когда сцена доиграет и ряд
    // с кнопкой удара соберётся заново
    if (!live) autoForget();
    send({ action: "auto" });
  });
  return box;
}

/** Нарисовать кнопку автобоя и строку под ней по текущему состоянию. */
function autoPaint(btn, said, on, delay) {
  btn.className = "btn auto-btn" + (on ? "" : " secondary");
  btn.textContent = "";
  const mark = document.createElement("span");
  mark.className = "auto-mark " + (on ? "stop" : "play");
  btn.appendChild(mark);
  const what = on ? "Бить самому" : "Автобой";
  btn.title = what;
  btn.setAttribute("aria-label", what);
  said.textContent = on
    ? "Игра бьёт за тебя" + (delay ? ": каждый ход через " + delay + " сек" : "")
    : "Игра будет выбирать удар за тебя"
      + (delay ? ": этот ход сразу, дальше через " + delay + " сек" : "");
}

// ---------- страховая компания ----------

let insuranceData = null;
let insuranceBusy = false;

async function loadInsurance() {
  try {
    const response = await fetch("api/insurance", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("insurance-note").textContent = "Страховая не открылась.";
      return;
    }
    renderInsurance(await response.json());
  } catch (error) {
    el("insurance-note").textContent = error.message;
  }
}

async function policyAction(payload) {
  if (insuranceBusy) return;
  insuranceBusy = true;
  try {
    const response = await fetch("api/insurance", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Страховая", data.error || "Не получилось.");
      return;
    }
    haptic((feedback) => feedback.notificationOccurred("success"));
    // Полис лежит в документах, а деньги — в карточке: перерисовываем и её
    if (data.card) render(data.card, true);
    if (data.insurance) renderInsurance(data.insurance);
    if (data.said) popup("Страховая", data.said);
  } catch (error) {
    popup("Страховая", "Сервер не ответил.");
  } finally {
    insuranceBusy = false;
  }
}

function renderInsurance(data) {
  insuranceData = data;
  el("shop-purse-insurance").textContent = "";
  el("shop-purse-insurance").appendChild(purse(data.credits));
  el("insurance-note").textContent =
    data.said
    || (data.by_pro
      ? "Полис держит PREMIUM — оформлять ничего не нужно."
      : data.insured
        ? "Полис на руках. Продлить можно в любой момент — месяц ляжет сверху."
        : "Первая услуга конторы: лечение травм по полису дешевле впятеро.");

  const body = el("insurance-body");
  body.textContent = "";
  body.appendChild(walletBar(data.purse, loadInsurance));
  // Полис на руках — показываем сам бланк: он же лежит в документах, и
  // это тот самый документ, а не его пересказ
  if (data.policy && data.policy.title) {
    body.appendChild(paperCard(data.policy));
  } else {
    body.appendChild(policyOffer(data));
  }
  body.appendChild(priceTable(data));
  body.appendChild(buyPolicyRow(data));
}

/** Полиса нет: что он такое и что даёт. */
function policyOffer(data) {
  const box = document.createElement("article");
  box.className = "paper offer";
  const title = document.createElement("h3");
  title.className = "paper-title";
  title.textContent = data.emoji + " " + data.title;
  const issuer = document.createElement("p");
  issuer.className = "paper-issuer";
  issuer.textContent = data.issuer;
  box.append(title, issuer);

  const gives = document.createElement("ul");
  gives.className = "paper-gives";
  data.gives.forEach((line) => {
    const li = document.createElement("li");
    li.textContent = line;
    gives.appendChild(li);
  });
  box.appendChild(gives);

  const note = document.createElement("p");
  note.className = "paper-note";
  note.textContent = data.note;
  box.appendChild(note);
  return box;
}

/** Прайс больницы с полисом и без: проценты словами убеждают хуже чисел. */
function priceTable(data) {
  const box = document.createElement("section");
  box.className = "policy-prices";
  const head = document.createElement("h3");
  head.className = "policy-prices-head";
  head.textContent = "Лечение травм: без полиса и с ним";
  box.appendChild(head);
  data.prices.forEach((line) => {
    const item = document.createElement("div");
    item.className = "policy-price";
    const title = document.createElement("span");
    title.className = "policy-price-title";
    title.textContent = line.title.charAt(0).toUpperCase() + line.title.slice(1);
    const was = document.createElement("span");
    was.className = "policy-price-was";
    was.textContent = num(line.full) + " 💰";
    const now = document.createElement("span");
    now.className = "policy-price-now";
    now.textContent = num(line.price) + " 💰";
    item.append(title, was, now);
    box.appendChild(item);
  });
  return box;
}

/** Кнопка покупки. Подписчику рядом с нулём стоит зачёркнутая цена. */
function buyPolicyRow(data) {
  const box = document.createElement("div");
  box.className = "policy-buy";

  const price = document.createElement("div");
  price.className = "policy-buy-price";
  price.textContent = num(data.price) + " 💰 за " + data.days + " дней";
  box.appendChild(price);

  // Полис держит подписка — объясняем, за что тогда кнопка берёт деньги
  if (data.why) {
    const why = document.createElement("p");
    why.className = "policy-buy-why";
    why.textContent = data.why;
    box.appendChild(why);
  }

  box.appendChild(
    button(data.action, {
      // Цену с кнопки не снимаем, даже когда платить нечем: по ней и видно,
      // сколько не хватает
      disabled: !data.affordable,
      hint:
        "Не хватает кредитов: полис стоит " + num(data.price)
        + " 💰, а " + purseNote(data.purse) + ".",
      onClick: () => policyAction({ action: "buy" }),
    })
  );
  return box;
}

// ---------- рынок: обмен между бойцами ----------
//
// Стол один, а смотрят на него двое, и каждый со своей страницы. Отсюда
// два правила, которым здесь подчинено всё остальное.
//
// Первое: страница ничего не решает сама. Что лежит на столе, сколько
// там кредитов и нажаты ли кнопки — приходит с сервера целиком, и
// перерисовывается тоже целиком. Догадка вида «я только что выложил
// меч, значит он там» разошлась бы с чужой правкой в ту же секунду.
//
// Второе: перерисовываем только когда стол правда поменялся. У сервера
// для этого есть `version`, и по нему собирается подпись состояния:
// опрос идёт каждые две секунды, а в поле для кредитов в это время
// набирают число. Перерисовка на каждый опрос сбрасывала бы набранное.

let tradeData = null;
let tradeTimer = null;
let tradeBusy = false;
let tradeShown = "";
// Сколько секунд осталось приглашению — тикает на странице, а не
// приходит с сервера двадцать раз: до конца минуты опрос успевает
// пройти тридцать раз, и каждый его ответ перерисовывал бы экран
let tradeClock = null;
// Когда пришёл последний ответ: по нему и дотикивают секунды
let tradeAt = 0;
// Чем кончился прошлый обмен. Сервер говорит это один раз — второй
// опрос через две секунды пришёл бы уже без записки, и человек успевал
// прочитать полфразы. Поэтому держим её на странице до первого действия
let tradeDone = "";

/** Подпись состояния: по ней видно, надо ли перерисовывать. */
function tradeShape(data) {
  const table = data.trade || {};
  const sides = table.id
    ? [table.mine, table.his].map((side) => [
        side.credits,
        side.ready,
        side.items.map((one) => one.kind + one.key + "x" + one.count).join(","),
      ])
    : [];
  return JSON.stringify([
    data.credits,
    data.done,
    table.id || 0,
    table.version || 0,
    sides,
    // Секунды в подпись не идут: их дотикивает страница
    (data.invite && data.invite.from_id) || 0,
    (data.sent && data.sent.to_id) || 0,
    (data.crowd || []).map((one) => [one.user_id, one.online, one.callable]),
  ]);
}

async function loadTrade() {
  try {
    const response = await fetch("api/trade", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("trade-note").textContent = "Рынок не открылся.";
      return;
    }
    showTrade(await response.json());
  } catch (error) {
    el("trade-note").textContent = error.message;
  }
}

function showTrade(data) {
  tradeData = data;
  tradeAt = Date.now();
  if (data.done) tradeDone = data.done;
  // За новым столом прошлому обмену места нет
  if (data.trade && data.trade.id) tradeDone = "";
  el("shop-purse-trade").textContent = "";
  el("shop-purse-trade").appendChild(purse(data.credits));
  const shape = tradeShape(data);
  if (shape === tradeShown) {
    tickInvite();
    return;
  }
  tradeShown = shape;
  renderTrade(data);
}

/** Перерисовать, вернув палец туда, где он был. */
function renderTrade(data) {
  const was = document.activeElement;
  const spot = was && el("trade-body").contains(was) ? was.id : "";
  const body = el("trade-body");
  body.textContent = "";

  // Чем кончился прошлый обмен — первой строкой и один раз: сервер
  // отдаёт эту фразу единожды, дальше её на странице уже нет
  el("trade-note").textContent = tradeDone || tradeHint(data);
  if (data.trade && data.trade.id) {
    body.appendChild(tradeTable(data.trade));
  } else {
    if (data.invite && data.invite.from_id) body.appendChild(inviteBanner(data.invite));
    if (data.sent && data.sent.to_id) body.appendChild(sentBanner(data.sent));
    body.appendChild(tradeCrowd(data.crowd || []));
  }

  if (spot && el(spot)) {
    const back = el(spot);
    back.focus();
    if (back.setSelectionRange) {
      const end = String(back.value).length;
      try {
        back.setSelectionRange(end, end);
      } catch (error) {
        // Не всякое поле умеет каретку — и не всякому это нужно
      }
    }
  }
  tickInvite();
}

function tradeHint(data) {
  if (data.trade && data.trade.id) return "";
  if (data.invite && data.invite.from_id) return "Тебе предлагают обмен.";
  if (data.sent && data.sent.to_id) return "Ждём ответа.";
  if (!(data.crowd || []).length) {
    return "На рынке пусто. Обмен идёт из рук в руки — нужен второй.";
  }
  return "Позови бойца к столу — и он ответит в течение минуты.";
}

async function tradeAction(payload) {
  if (tradeBusy) return;
  tradeBusy = true;
  // Нажали — значит записку прочли
  tradeDone = "";
  tradeShown = "";
  try {
    const response = await fetch("api/trade", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Обмен", data.error || "Не получилось.");
      // Отказ мог случиться потому, что стол уже другой: перечитываем
      await loadTrade();
      return;
    }
    haptic((feedback) => feedback.impactOccurred("light"));
    showTrade(data);
  } catch (error) {
    popup("Обмен", "Сервер не ответил.");
  } finally {
    tradeBusy = false;
  }
}

// ---------- кто на рынке ----------

function tradeCrowd(crowd) {
  const box = document.createElement("div");
  box.className = "crowd";
  const online = crowd.filter((one) => one.online);
  const away = crowd.filter((one) => !one.online);
  // В сети — выше: с этим обмен состоится сейчас. Ушедшего звать можно,
  // но ответить он сможет, только пока приглашение живо
  if (online.length) box.appendChild(crowdGroup("🟢 В сети", online));
  if (away.length) box.appendChild(crowdGroup("Не в клубе", away));
  return box;
}

function crowdGroup(title, rows) {
  const box = document.createElement("section");
  box.className = "crowd-group";
  const head = document.createElement("h2");
  head.className = "crowd-head";
  head.textContent = title + " · " + rows.length;
  box.appendChild(head);
  rows.forEach((one) => box.appendChild(crowdRow(one)));
  return box;
}

function crowdRow(one) {
  const box = document.createElement("div");
  box.className = "fighter" + (one.online ? "" : " away");

  const face = document.createElement("span");
  face.className = "fighter-class";
  face.textContent = one.fclass.emoji;

  const name = document.createElement("span");
  name.className = "fighter-name";
  name.textContent = one.pro
    ? one.nickname + " " + (one.badge || "💎")
    : one.nickname;

  const level = document.createElement("span");
  level.className = "fighter-level";
  level.textContent = "[" + one.level + "]";

  box.append(face, name, level);
  if (one.callable) {
    box.appendChild(
      button("Обмен", {
        onClick: () => tradeAction({ action: "invite", user_id: one.user_id }),
      })
    );
  } else {
    const why = document.createElement("span");
    why.className = "crowd-busy";
    why.textContent = one.trading ? "Уже меняется" : "Занят";
    box.appendChild(why);
  }
  return box;
}

// ---------- приглашения ----------

function inviteBanner(invite) {
  const box = document.createElement("section");
  box.className = "invite";
  const text = document.createElement("p");
  text.className = "invite-text";
  text.textContent = invite.from_name + " предлагает обмен.";
  const clock = document.createElement("p");
  clock.className = "invite-clock";
  clock.id = "invite-clock";
  box.append(text, clock);

  const row = document.createElement("div");
  row.className = "invite-buttons";
  row.appendChild(button("Согласиться", { onClick: () => tradeAction({ action: "accept" }) }));
  row.appendChild(
    button("Отказаться", {
      secondary: true,
      onClick: () => tradeAction({ action: "decline" }),
    })
  );
  box.appendChild(row);
  return box;
}

function sentBanner(sent) {
  const box = document.createElement("section");
  box.className = "invite sent";
  const text = document.createElement("p");
  text.className = "invite-text";
  text.textContent = "Ждём ответа: " + sent.name + ".";
  const clock = document.createElement("p");
  clock.className = "invite-clock";
  clock.id = "invite-clock";
  box.append(text, clock);
  box.appendChild(
    button("Забрать приглашение", {
      secondary: true,
      onClick: () => tradeAction({ action: "withdraw" }),
    })
  );
  return box;
}

/** Секунды приглашения дотикиваются на месте, без нового запроса. */
function tickInvite() {
  const shown = el("invite-clock");
  if (!shown || !tradeData) return;
  const invite = (tradeData.invite && tradeData.invite.from_id)
    ? tradeData.invite
    : tradeData.sent;
  if (!invite) return;
  const left = Math.max(0, invite.seconds_left - Math.round(tradeAge() / 1000));
  shown.textContent = left
    ? "Осталось " + left + " " + plural(left, "секунда", "секунды", "секунд")
    : "Время вышло.";
}

function tradeAge() {
  return tradeAt ? Date.now() - tradeAt : 0;
}

// ---------- стол ----------

function tradeTable(table) {
  const box = document.createElement("section");
  box.className = "table";
  box.appendChild(tradeHalf(table.his, false, table));
  box.appendChild(tradeHalf(table.mine, true, table));
  box.appendChild(tradeButtons(table));
  return box;
}

function tradeHalf(side, own, table) {
  const box = document.createElement("div");
  box.className = "half" + (own ? " own" : "") + (side.ready ? " ready" : "");

  const head = document.createElement("div");
  head.className = "half-head";
  const who = document.createElement("span");
  who.className = "half-who";
  who.textContent = own ? "Ты отдаёшь" : side.nickname + " отдаёт";
  const mark = document.createElement("span");
  mark.className = "half-mark";
  mark.textContent = side.ready ? "✅ Готов" : "⏳ Думает";
  head.append(who, mark);
  box.appendChild(head);

  box.appendChild(own ? ownCredits(side, table) : theirCredits(side));

  const list = document.createElement("div");
  list.className = "half-items";
  if (!side.items.length) {
    const empty = document.createElement("p");
    empty.className = "half-empty";
    empty.textContent = own ? "Пока ничего не выложено." : "Пока ничего не выложил.";
    list.appendChild(empty);
  }
  side.items.forEach((one) => list.appendChild(tableItem(one, own)));
  box.appendChild(list);

  if (own) {
    box.appendChild(
      button("Выложить вещь", {
        secondary: true,
        onClick: () => openBasket(table),
      })
    );
  }
  return box;
}

function theirCredits(side) {
  const row = document.createElement("p");
  row.className = "half-credits";
  row.textContent = side.credits
    ? num(side.credits) + " 💰"
    : "Без кредитов";
  return row;
}

// Кредиты уходят на сервер по окончании набора, а не на каждую цифру:
// иначе «1000» успело бы отправиться как 1, 10 и 100, и каждое из них
// сбросило бы согласие соперника
function ownCredits(side, table) {
  const row = document.createElement("div");
  row.className = "half-credits own";
  const field = document.createElement("input");
  field.type = "number";
  field.id = "trade-credits";
  field.inputMode = "numeric";
  field.min = "0";
  field.max = String(table.max_credits);
  field.value = String(side.credits);
  field.addEventListener("change", () => {
    const amount = Math.max(0, Math.min(table.max_credits, Number(field.value) || 0));
    field.value = String(amount);
    if (amount !== side.credits) tradeAction({ action: "credits", credits: amount });
  });
  const tail = document.createElement("span");
  tail.className = "half-max";
  tail.textContent = "💰 из " + num(table.max_credits);
  row.append(field, tail);
  return row;
}

function tableItem(one, own) {
  const box = document.createElement("div");
  box.className = "lot";

  const pic = document.createElement("div");
  pic.className = "lot-pic";
  pic.appendChild(slotPicture(one, one.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "lot-body";
  const title = document.createElement("div");
  title.className = "lot-title";
  title.textContent = one.stack ? one.title + " ×" + one.count : one.title;
  body.appendChild(title);
  if (one.wear_text) {
    const wear = document.createElement("div");
    wear.className = "lot-wear";
    wear.textContent = one.wear_text;
    body.appendChild(wear);
  }
  box.appendChild(body);

  if (own) {
    const off = document.createElement("button");
    off.type = "button";
    off.className = "lot-off";
    off.textContent = "✕";
    off.title = "Убрать со стола";
    off.setAttribute("aria-label", "Убрать «" + one.title + "» со стола");
    off.addEventListener("click", () =>
      tradeAction({ action: "item", kind: one.kind, key: one.key, count: 0 })
    );
    box.appendChild(off);
  }
  return box;
}

function tradeButtons(table) {
  const row = document.createElement("div");
  row.className = "table-buttons";
  const mine = table.mine;
  if (mine.ready) {
    row.appendChild(
      button("Передумать", {
        secondary: true,
        onClick: () => tradeAction({ action: "unconfirm" }),
      })
    );
  } else {
    row.appendChild(
      button("Подтвердить", {
        disabled: mine.empty && table.his.empty,
        hint: "Пустой стол менять не на что.",
        onClick: () => tradeAction({ action: "confirm" }),
      })
    );
  }
  row.appendChild(
    button("Отказаться", {
      secondary: true,
      onClick: () => tradeAction({ action: "cancel" }),
    })
  );
  const note = document.createElement("p");
  note.className = "table-note";
  note.textContent = table.waiting
    ? "Ты готов. Ждём второго."
    : "Любая правка стола снимает оба согласия.";
  row.appendChild(note);
  return row;
}

// ---------- рюкзак у стола ----------
//
// Чужой рюкзак сюда не приходит вовсе: соперник видит выложенное, а не
// то, что у тебя есть.

function openBasket(table) {
  openSheet("Что выложить", "Не больше " + table.max_items + " предметов за раз");
  const list = el("sheet-list");
  if (!table.basket.length) {
    const empty = document.createElement("p");
    empty.className = "sheet-note";
    empty.textContent = "Рюкзак пуст. Надетое сначала снимают.";
    list.appendChild(empty);
    return;
  }
  table.basket.forEach((one) => list.appendChild(basketRow(one)));
}

function basketRow(one) {
  const box = document.createElement("div");
  box.className = "lot" + (one.on_table ? " on" : "");

  const pic = document.createElement("div");
  pic.className = "lot-pic";
  pic.appendChild(slotPicture(one, one.icon));
  box.appendChild(pic);

  const body = document.createElement("div");
  body.className = "lot-body";
  const title = document.createElement("div");
  title.className = "lot-title";
  title.textContent = one.title;
  body.appendChild(title);
  const under = document.createElement("div");
  under.className = "lot-wear";
  under.textContent = one.stack
    ? "В рюкзаке: " + one.max_count + " шт."
    : one.wear_text;
  body.appendChild(under);
  box.appendChild(body);

  // У склянок вместо «выложить» — сколько штук: их передают числом, и
  // четыре разных эликсира не должны стоить четырёх мест на столе
  if (one.stack) {
    box.appendChild(stackPicker(one));
  } else {
    box.appendChild(
      button(one.on_table ? "Убрать" : "Выложить", {
        secondary: one.on_table,
        onClick: () => {
          closeSheet();
          tradeAction({
            action: "item",
            kind: one.kind,
            key: one.key,
            count: one.on_table ? 0 : 1,
          });
        },
      })
    );
  }
  return box;
}

function stackPicker(one) {
  const box = document.createElement("div");
  box.className = "stack";
  const field = document.createElement("input");
  field.type = "number";
  field.inputMode = "numeric";
  field.min = "0";
  field.max = String(one.max_count);
  field.value = String(one.count);
  field.className = "stack-count";
  box.appendChild(field);
  box.appendChild(
    button("На стол", {
      onClick: () => {
        const count = Math.max(0, Math.min(one.max_count, Number(field.value) || 0));
        closeSheet();
        tradeAction({ action: "item", kind: one.kind, key: one.key, count });
      },
    })
  );
  return box;
}

// ---------- опрос ----------
//
// Стол общий, и чужую правку видно только запросом: две секунды — то же
// сердцебиение, что на ринге.

function startTradeWatch() {
  loadTrade();
  if (tradeTimer) return;
  tradeTimer = setInterval(loadTrade, 2000);
  tradeClock = setInterval(tickInvite, 1000);
}

function stopTradeWatch() {
  if (tradeTimer) clearInterval(tradeTimer);
  if (tradeClock) clearInterval(tradeClock);
  tradeTimer = null;
  tradeClock = null;
}

// ---------- автошкола и участок ----------
//
// Один экран на весь путь: запись на курс, три дня учёбы, билет и то,
// чем он кончился. Какой шаг показывать, решает сервер — страница рисует
// тот, который ей назвали, и ничего не досчитывает сама. Верного ответа
// на странице нет вовсе: вопрос приходит по одному, ответ сверяет сервер.

let schoolData = null;
let schoolBusy = false;
let examTimer = null;
// Что выбрано в текущем вопросе. Подтверждают кнопкой: нажатие на
// вариант — это выбор, а не ответ, и передумать до подтверждения можно
let examPick = null;

async function loadSchool() {
  try {
    const response = await fetch("api/school", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("school-note").textContent = "Автошкола не открылась.";
      return;
    }
    renderSchool(await response.json());
  } catch (error) {
    el("school-note").textContent = error.message;
  }
}

async function schoolAction(payload) {
  if (schoolBusy) return;
  schoolBusy = true;
  try {
    const response = await fetch("api/school", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Автошкола", data.error || "Не получилось.");
      await loadSchool();
      return;
    }
    haptic((feedback) => feedback.impactOccurred("light"));
    if (data.card) render(data.card, true);
    examPick = null;
    renderSchool(data);
    // Итог экзамена говорим всплывашкой: это событие, а не строка на
    // экране, и пропустить его нельзя
    if (data.attempt && data.attempt.done) {
      popup(
        data.attempt.passed ? "Экзамен сдан" : "Экзамен не сдан",
        data.said
      );
    }
  } catch (error) {
    popup("Автошкола", "Сервер не ответил.");
  } finally {
    schoolBusy = false;
  }
}

function renderSchool(data) {
  schoolData = data;
  el("shop-purse-school").textContent = "";
  el("shop-purse-school").appendChild(purse(data.credits));
  el("school-note").textContent = data.said || data.note;

  const body = el("school-body");
  body.textContent = "";
  stopExamClock();

  // Идёт билет — на экране только он: уходить с половины экзамена
  // некуда, а доска с ценой курса под вопросом отвлекала бы
  if (data.stage === "exam" && data.question && data.question.text) {
    body.appendChild(examBox(data));
    startExamClock(data);
    return;
  }
  body.appendChild(courseBox(data));
  // Чем платить за курс — выбирают здесь же, как в лавке: за ним иначе
  // пришлось бы идти в банк и возвращаться
  if (data.stage === "new") body.appendChild(walletBar(data.purse, loadSchool));
}

/** Курс: цена, обратный отсчёт учёбы и запись на экзамен. */
function courseBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Курс на права";
  box.appendChild(head);

  const rows = [
    ["Курс", data.full_price + " 💰"],
    ["Самостоятельная учёба", data.study_days + " дня"],
    ["Экзамен", data.schedule],
    ["Билет", data.questions + " вопросов, " + data.minutes + " минут"],
    ["Ошибки", "прощается " + data.mistakes],
    // Цена пересдачи стоит на доске всегда, а не только у провалившего:
    // её называют до экзамена, а не после
    ["Пересдача", data.full_retake_price + " 💰, в следующий день приёма"],
  ];
  box.appendChild(sheetRows(rows));

  if (data.stage === "study") {
    const left = document.createElement("p");
    left.className = "screen-note";
    left.textContent =
      "До экзамена: " + studySpell(data.study_left) + " (с " + data.study_until + ")";
    box.appendChild(left);
  }
  if (data.stage === "ready" && !data.open) {
    const when = document.createElement("p");
    when.className = "screen-note";
    when.textContent = "Ближайший экзамен: " + data.next_exam;
    box.appendChild(when);
  }
  // Сидел за билетом в это же окно — ждать следующего: час следующего
  // приёма и считает сервер, страница его только показывает
  if (data.stage === "ready" && data.tried_today) {
    const again = document.createElement("p");
    again.className = "screen-note";
    again.textContent = "Пересдача: " + data.retake_at;
    box.appendChild(again);
  }

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (data.stage === "new") {
    buttons.appendChild(
      button("Записаться · " + data.price + " 💰", {
        onClick: () => schoolAction({ action: "enroll" }),
      })
    );
  } else if (data.stage === "ready") {
    // Три состояния кнопки: открыто и можно, открыто но сегодня уже
    // сидел, закрыто вовсе. Цену пересдачи пишем прямо на кнопке —
    // платное действие не должно удивлять ценой после нажатия
    const shut = !data.open || data.tried_today;
    const title = data.tried_today
      ? "Сегодня уже сдавал"
      : !data.open
        ? "Экзамен закрыт"
        : data.retake
          ? "Пересдача · " + data.retake_price + " 💰"
          : "Записаться на экзамен";
    buttons.appendChild(
      button(title, {
        disabled: shut,
        hint: data.tried_today
          ? "Пересдача — в следующий день приёма: " + data.retake_at
          : "Экзамен принимают " + data.schedule,
        onClick: () => schoolAction({ action: "exam" }),
      })
    );
  } else if (data.stage === "passed") {
    const where = document.createElement("p");
    where.className = "screen-note";
    where.textContent =
      "Экзамен сдан " + data.passed_at + ". Права выдают в полицейском участке.";
    box.appendChild(where);
  }
  if (buttons.children.length) box.appendChild(buttons);
  return box;
}

/** Билет: вопрос, картинка, варианты и кнопка подтверждения. */
function examBox(data) {
  const one = data.question;
  const box = document.createElement("section");
  box.className = "exam";

  const head = document.createElement("div");
  head.className = "exam-head";
  const count = document.createElement("span");
  count.textContent = "Вопрос " + one.number + " из " + one.total;
  const clock = document.createElement("span");
  clock.id = "exam-clock";
  clock.className = "exam-clock";
  clock.textContent = clockText(data.seconds_left);
  head.append(count, clock);
  box.appendChild(head);

  // Ошибка на счету одна: показываем её сразу, а не в конце
  const mistakes = document.createElement("div");
  mistakes.className = "exam-wrong" + (data.wrong ? " on" : "");
  mistakes.textContent = data.wrong
    ? "Ошибка: " + data.wrong + " из " + (data.mistakes + 1)
    : "Ошибок нет";
  box.appendChild(mistakes);

  const text = document.createElement("div");
  text.className = "question-text";
  text.textContent = one.text;
  box.appendChild(text);

  if (one.image) {
    const pic = document.createElement("img");
    pic.className = "exam-pic";
    pic.src = one.image;
    pic.alt = "";
    box.appendChild(pic);
  }

  one.options.forEach((option, at) => {
    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "answer" + (examPick === at ? " on" : "");
    pick.textContent = option;
    pick.addEventListener("click", () => {
      examPick = at;
      renderSchool(schoolData);
    });
    box.appendChild(pick);
  });

  const row = document.createElement("div");
  row.className = "quiz-buttons";
  row.appendChild(
    button("Ответить", {
      disabled: examPick === null,
      hint: "Сначала выбери вариант.",
      onClick: () => schoolAction({ action: "answer", option: examPick }),
    })
  );
  box.appendChild(row);
  return box;
}

// «2 дня 4 часа» — для долгого ожидания: в часах трое суток читаются
// как «71 час», а человек ждёт дни
function studySpell(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  const days = Math.floor(whole / 86400);
  const hours = Math.floor((whole % 86400) / 3600);
  const parts = [];
  if (days) parts.push(days + " " + plural(days, "день", "дня", "дней"));
  if (hours) parts.push(hours + " " + plural(hours, "час", "часа", "часов"));
  return parts.length ? parts.join(" ") : longSpell(whole);
}

function clockText(seconds) {
  const left = Math.max(0, seconds);
  const minutes = Math.floor(left / 60);
  return minutes + ":" + String(left % 60).padStart(2, "0");
}

// Часы билета идут на странице, а решает время сервер: истёкшая попытка
// отказывает в ответе, даже если стрелки на экране ещё не дошли
function startExamClock(data) {
  stopExamClock();
  let left = data.seconds_left;
  examTimer = setInterval(() => {
    left -= 1;
    const clock = el("exam-clock");
    if (!clock) {
      stopExamClock();
      return;
    }
    clock.textContent = clockText(left);
    if (left <= 0) {
      stopExamClock();
      loadSchool();
    }
  }, 1000);
}

function stopExamClock() {
  if (examTimer) clearInterval(examTimer);
  examTimer = null;
}

// ---------- бонусный пулл недели ----------

/** Полка бонусов: три дела, лестница у каждого и общий счёт.

    Одна на две стороны: у семьи и у города дела разные, а вид один —
    и рисовать его дважды значило бы однажды разойтись. Кто что
    считает, уже решено на сервере, здесь только числа. */
function bonusBox(bonus) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🏆 " + (bonus.title || "Бонусы недели");
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Неделя кончится " + bonus.ends_text + " — через " + bonus.left_text
    + ". Набежало " + num(bonus.pool) + " из " + num(bonus.top) + " 💰"
    + (bonus.to_vault ? " — уйдут в сейф семьи." : " — разойдутся по людям.");
  box.appendChild(note);

  (bonus.rows || []).forEach((row) => box.appendChild(bonusRow(row)));

  if (bonus.split) box.appendChild(splitBox(bonus.split));

  if (bonus.last) {
    const last = document.createElement("p");
    last.className = "thing-note";
    last.textContent =
      "За прошлую неделю пришло " + num(bonus.last.amount) + " 💰 ("
      + bonus.last.paid_text + ").";
    box.appendChild(last);
  }
  return box;
}

/** Одно дело: сколько сделано, на какой ступени и что дальше. */
function bonusRow(row) {
  const box = document.createElement("article");
  box.className = "bonus-row" + (row.step ? " earned" : "");

  const line = document.createElement("header");
  line.className = "bonus-head";
  const name = document.createElement("span");
  name.className = "bonus-name";
  name.textContent = row.title;
  const award = document.createElement("span");
  award.className = "bonus-award";
  award.textContent = row.award ? num(row.award) + " 💰" : "—";
  line.append(name, award);
  box.appendChild(line);

  const said = document.createElement("p");
  said.className = "bonus-note";
  said.textContent =
    "Сделано " + num(row.done) + " " + row.unit
    + (row.left
        ? " · до " + num(row.need) + " ещё " + num(row.left)
          + " (" + num(row.next_award) + " 💰)"
        : " · выше ступени нет");
  box.appendChild(said);

  // Лестница целиком: по ней видно не только где ты, но и куда идти
  const steps = document.createElement("div");
  steps.className = "bonus-steps";
  (row.steps || []).forEach((step, number) => {
    const one = document.createElement("span");
    const reached = number < row.step;
    one.className = "bonus-step"
      + (reached ? " done" : "")
      + (number === row.step - 1 ? " now" : "");
    one.textContent = "от " + num(step.need) + " · " + num(step.award);
    steps.appendChild(one);
  });
  box.appendChild(steps);
  return box;
}

/** Как участок делит пулл — строкой под делами. Читают все. */
function splitBox(split) {
  const box = document.createElement("div");
  box.className = "bonus-split";
  const said = document.createElement("p");
  said.className = "bonus-note";
  said.textContent = "Делим: " + split.title.toLowerCase() + ". " + split.note
    + (split.can_set ? " Поменять — в кабинете." : "");
  box.appendChild(said);
  return box;
}

/** Полка дележа в кабинете: слово начальника и две кнопки.

    Кнопки стоят здесь и только здесь: дележ — настройка, а не дело
    недели, и решают её заранее, в кабинете, а не на бегу в дежурной
    части. В сводке от неё остаётся строка о том, как делят сейчас. */
function splitShelf(bonus) {
  const split = bonus.split || {};
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Дележ премии";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Набежало за неделю " + num(bonus.pool) + " из " + num(bonus.top)
    + " 💰 — в понедельник уйдут сотрудникам сами. " + (split.note || "");
  box.appendChild(note);

  if (split.can_set) {
    const row = document.createElement("div");
    row.className = "bubbles";
    (split.options || []).forEach((one) => {
      row.appendChild(
        chip(one.title, one.mine, () => policeAction({
          action: "split", split: one.code,
        }))
      );
    });
    box.appendChild(row);
  }
  return box;
}

// ---------- участок: выдача прав ----------

let policeBusy = false;
let policeData = null;

async function loadPolice() {
  try {
    const response = await fetch("api/police", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("police-note").textContent = "Участок не открылся.";
      return;
    }
    renderPolice(await response.json());
  } catch (error) {
    el("police-note").textContent = error.message;
  }
}

async function takeLicence() {
  if (policeBusy) return;
  policeBusy = true;
  try {
    const response = await fetch("api/licence", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: "{}",
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Участок", data.error || "Не получилось.");
      await loadPolice();
      return;
    }
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderPolice(data);
    popup("🪪 Права получены", data.said);
  } catch (error) {
    popup("Участок", "Сервер не ответил.");
  } finally {
    policeBusy = false;
  }
}

// Какую часть участка смотрим: дежурную часть, оружейку или кабинет
// начальника. У кабинета своя лента, как у вкладок семьи в особняке
let policeTab = "duty";

function pickPoliceTab(name) {
  policeTab = name;
  if (policeData) renderPolice(policeData);
}

function renderPolice(data) {
  policeData = data;
  el("police-note").textContent = data.said || data.note;
  const body = el("police-body");
  body.textContent = "";

  // Срок — первым делом: сидящему всё остальное пока не нужно
  if (data.jail && data.jail.left) body.appendChild(jailBox(data.jail));

  const office = data.office || {};
  const armoury = data.armoury || {};
  const armed = Boolean((armoury.rack || []).length);
  if (!office.post && policeTab === "office") policeTab = "duty";
  if (!armed && policeTab === "armoury") policeTab = "duty";
  // Лента вверху: дежурная часть, оружейка, кабинет начальника и вход
  // в войну. Кабинет открывает должность, а не значок: в дежурную
  // часть ходят все сотрудники, за форму и казну отвечает один.
  // Оружейка — тоже по должности: оружие выдают тому, кто на смене
  if (data.badge) {
    const tabs = document.createElement("div");
    tabs.className = "bubbles";
    tabs.id = "police-tabs";
    if (office.post || armed) {
      tabs.appendChild(
        chip("🚓 Дежурная часть", policeTab === "duty",
             () => pickPoliceTab("duty"))
      );
    }
    if (armed) {
      tabs.appendChild(
        chip("🧰 Склад", policeTab === "armoury",
             () => pickPoliceTab("armoury"))
      );
    }
    if (office.post) {
      tabs.appendChild(
        chip("🗄 Кабинет", policeTab === "office",
             () => pickPoliceTab("office"))
      );
    }
    tabs.appendChild(chip("🚩 Территории", false, () => openTurf("police")));
    body.appendChild(tabs);
  }

  if (policeTab === "armoury" && armed) {
    body.appendChild(armouryBox(armoury));
    return;
  }

  if (policeTab === "office" && office.post) {
    body.appendChild(officeBudgetBox(office));
    // В кабинете от пулла только дележ: сам счёт недели стоит в
    // дежурной части, и показывать его дважды незачем
    if (data.bonus && data.bonus.split) {
      body.appendChild(splitShelf(data.bonus));
    }
    body.appendChild(officeRackBox(office));
    body.appendChild(officeStoreBox(office));
    return;
  }

  // Ордер на себя — выше своих дел: человек, которого ищут, пришёл в
  // участок не читать сводку, а решать, что с этим делать
  if (data.warrant && data.warrant.cases) {
    body.appendChild(warrantBox(data.warrant));
  }
  // Свои дела — всем, сводка по городу — только при значке
  if ((data.mine || []).length) body.appendChild(myCasesBox(data));
  // Угнанное у тебя: заявление пишут здесь, и пишет его хозяин
  if ((data.stolen || []).length) body.appendChild(stolenBox(data));
  // Изъятое лежит в участке до востребования: своё забирают здесь
  if ((data.impound || []).length) body.appendChild(impoundBox(data));
  // Стоянка у участка: городская и безопасная — отсюда не угоняют
  if ((data.parking || []).length) body.appendChild(stationParkingBox(data));
  if (data.badge) {
    // Розыск машин: где стоит каждая и что с ней делать на месте
    if ((data.found || []).length) body.appendChild(wantedCarsBox(data));
    // Автоучёт: кто на чём ездит, с номерами. Штраф — тут же
    if ((data.traffic || []).length) body.appendChild(trafficBox(data));
    // Гараж участка — первым делом: машину берут и сдают, идя мимо, а
    // сводку читают сидя. Видят его все сотрудники: машины выдают им
    if ((data.garage || []).length) body.appendChild(stationGarageBox(data));
    body.appendChild(dutyWeekBox(data));
    // Бонусный пулл участка: зарабатывают его все вместе, и счёт
    // недели видит каждый сотрудник, а не только кресло
    if (data.bonus && data.bonus.rows) body.appendChild(bonusBox(data.bonus));
    if ((data.wanted || []).length) body.appendChild(wantedBox(data));
    body.appendChild(dutyBoardBox(data));
  }

  if ((data.jobs || []).length) body.appendChild(dutyJobsBox(data));

  if (data.licence && data.licence.title) {
    body.appendChild(paperCard(data.licence));
  }
  if (!data.can_take) return;

  const row = document.createElement("div");
  row.className = "thing-buttons";
  row.appendChild(button("Получить права", { onClick: () => takeLicence() }));
  body.appendChild(row);
}

/** Угнанное у тебя: номер, час и заявление. */
function stolenBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🚗 Угон";
  box.appendChild(head);

  data.stolen.forEach((one) => {
    const row = document.createElement("article");
    box.appendChild(row);
    row.className = "case";
    const line = document.createElement("header");
    line.className = "case-head";
    const who = document.createElement("span");
    who.className = "case-who";
    who.textContent = one.title + " · " + one.plate;
    const when = document.createElement("span");
    when.className = "case-sum";
    when.textContent = one.at;
    line.append(who, when);
    row.appendChild(line);

    const said = document.createElement("p");
    said.className = "case-note";
    said.textContent = one.filed
      ? "Заявление написано: машину ищут по номеру."
      : "Заявления нет — пока его нет, город в это дело не лезет.";
    row.appendChild(said);

    if (!one.can_file) return;
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Заявить об угоне", {
        onClick: () => policeAction({ action: "file_theft", car: one.id }),
      })
    );
    row.appendChild(buttons);
  });
  return box;
}

/** Изъятое: лежит в участке, пока хозяин не придёт. */
function impoundBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🔐 Изъятое";
  box.appendChild(head);

  data.impound.forEach((one) => {
    const row = document.createElement("div");
    row.className = "bracket-side";
    const name = document.createElement("span");
    name.className = "bracket-name";
    name.textContent = one.title + " · " + one.plate + " · " + one.owner;
    row.appendChild(name);
    if (one.mine) {
      // Цена стоит на кнопке: угнанное возвращают даром, а изъятое за
      // своё же нарушение — за плату, и знать это надо до нажатия
      const take = button(
        one.fee ? "Забрать · " + num(one.fee) + " 💰" : "Забрать",
        { onClick: () => policeAction({ action: "claim", car: one.id }) }
      );
      take.classList.add("btn-small");
      row.appendChild(take);
    }
    box.appendChild(row);
  });
  return box;
}

/** Розыск машин: где стоит каждая и что с ней делать на месте. */
function wantedCarsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🔎 Розыск машин · " + data.found.length;
  box.appendChild(head);

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = "Машину возвращает не кнопка, а сотрудник: доедь "
    + "туда, где она стоит.";
  box.appendChild(said);

  data.found.forEach((one) => {
    const row = document.createElement("article");
    row.className = "case" + (one.here ? " mine" : "");
    const line = document.createElement("header");
    line.className = "case-head";
    const who = document.createElement("span");
    who.className = "case-who";
    who.textContent = one.plate + " · " + one.title;
    const where = document.createElement("span");
    where.className = "case-sum";
    where.textContent = one.lost ? "след потерян" : one.where_title;
    line.append(who, where);
    row.appendChild(line);

    const note = document.createElement("p");
    note.className = "case-note";
    note.textContent = one.lost
      ? "Номер, скорее всего, перебит: ищи по автоучёту."
      : [
          one.street ? "брошена у здания" : "у " + one.holder,
          one.street ? "" : (one.online ? "он в городе" : "его нет в сети"),
        ].filter(Boolean).join(" · ");
    row.appendChild(note);

    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    if (one.can_deliver) {
      buttons.appendChild(
        button("Доставить в участок", {
          onClick: () => policeAction({ action: "deliver", car: one.car }),
        })
      );
    }
    if (one.can_take) {
      buttons.appendChild(
        button("Забрать у угонщика", {
          onClick: () => policeAction({ action: "take", car: one.car }),
        })
      );
    }
    if (one.can_arrest) {
      buttons.appendChild(
        button("Задержать", {
          onClick: () => crowdAction({
            action: "arrest", user: one.holder_id,
          }),
        })
      );
    }
    if (buttons.children.length) row.appendChild(buttons);
    box.appendChild(row);
  });
  return box;
}

/** Стоянка у участка: поставить своё и забрать своё. */
function stationParkingBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🅿️ Стоянка у участка";
  box.appendChild(head);

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = "Под фонарём и на виду: отсюда машину не угонят. "
    + "Место платное, цена своя у каждой машины — забрать её даром.";
  box.appendChild(said);

  data.parking.forEach((one) => {
    const row = document.createElement("div");
    row.className = "bracket-side";
    const name = document.createElement("span");
    name.className = "bracket-name";
    // Цена стоит на самой строке, а не только на кнопке: по стоянке
    // смотрят, во что встанет ночь, а не что нажать
    name.textContent = one.title + " · " + one.plate
      + (one.here ? "" : " · " + one.fee + " 💰");
    row.appendChild(name);
    const act = button(one.here ? "Забрать" : "Поставить за " + one.fee, {
      disabled: Boolean(!one.here && !one.can_park),
      hint: "Не хватает денег на место. Стоянка берёт полдня аренды.",
      onClick: () => policeAction({
        action: one.here ? "unpark" : "park", car: one.code,
      }),
    });
    act.classList.add("btn-small");
    row.appendChild(act);
    box.appendChild(row);
  });
  return box;
}

/** Автоучёт: все машины города, их номера и что с ними не так. */
function trafficBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🚦 Автоучёт · " + data.traffic.length;
  box.appendChild(head);

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = "Штраф за руль без прав — " + num(data.fine)
    + " 💰, за перебитый номер — " + num(data.fine_plate)
    + " 💰 и машина на склад. Кнопки работают на месте: учёт говорит, "
    + "кого искать, а не заменяет дорогу.";
  box.appendChild(said);

  data.traffic.forEach((one) => {
    const row = document.createElement("article");
    row.className = "case" + (one.wanted ? " mine" : "");
    const line = document.createElement("header");
    line.className = "case-head";
    const who = document.createElement("span");
    who.className = "case-who";
    who.textContent = one.plate + " · " + one.owner;
    const mark = document.createElement("span");
    mark.className = "case-sum";
    mark.textContent = one.licence ? "права есть" : "без прав";
    line.append(who, mark);
    row.appendChild(line);

    const said = document.createElement("p");
    said.className = "case-note";
    said.textContent = [
      one.title,
      one.where,
      one.wanted ? "в розыске" : one.stolen ? "числится угнанной" : "",
      one.online ? "в городе" : "не в сети",
    ].filter(Boolean).join(" · ");
    row.appendChild(said);

    // Перебитый номер виден только полиции: город выдавал другой, и
    // в базе он остался. Это и есть сверка с базой
    if (one.restamped) {
      const fake = document.createElement("p");
      fake.className = "case-note hot";
      fake.textContent = "Номер перебит: в базе — " + one.plate_first;
      row.appendChild(fake);
    }
    if (!one.can_fine && !one.can_seize) {
      // Нарушение видно, а руки коротки: до машины надо доехать
      if ((one.restamped || (one.driving && !one.licence)) && !one.here) {
        const far = document.createElement("p");
        far.className = "case-note";
        far.textContent = "Не здесь: за этим надо доехать.";
        row.appendChild(far);
      }
      box.appendChild(row);
      return;
    }
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    if (one.can_fine) {
      buttons.appendChild(
        button("Оштрафовать", {
          onClick: () => policeAction({ action: "fine", car: one.id }),
        })
      );
    }
    if (one.can_seize) {
      buttons.appendChild(
        button("Изъять за номер", {
          secondary: true,
          onClick: () => policeAction({ action: "seize", car: one.id }),
        })
      );
    }
    row.appendChild(buttons);
    box.appendChild(row);
  });
  return box;
}

/** Кабинет: казна города, норма недели и жалованье кресла. */
function officeBudgetBox(office) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Бюджет";
  box.appendChild(head);
  const week = office.week || {};
  box.appendChild(
    paperRows([
      ["В копилке", num(office.vault || 0) + " 💰"],
      ["На службе", String(office.officers || 0)],
      ["Задержаний", (week.arrests || 0) + " из " + (week.target || 0)],
      ["Премия за норму", num(week.bonus || 0) + " 💰"],
      ["Жалованье кресла", num(office.salary || 0) + " 💰 в неделю"],
    ])
  );
  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = "Копилка делится поровну между всеми, кто на службе, "
    + "в понедельник. Норма — половина нападений за неделю.";
  box.appendChild(said);
  return box;
}

/** Кабинет: стойка с формой. Берёт её тот, кто в кресле. */
function officeRackBox(office) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Форма начальника · " + office.taken
    + " из " + (office.rack || []).length;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = "Форма числится за креслом, а не за тобой: продать, "
    + "переслать или спрятать её нельзя, а при уходе с должности она "
    + "вернётся на склад сама.";
  box.appendChild(note);

  (office.rack || []).forEach((one) => box.appendChild(rackRow(one)));

  if ((office.rack || []).some((one) => one.taken)) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Сдать всё", {
        secondary: true,
        onClick: () => policeAction({ action: "hand_kit" }),
      })
    );
    box.appendChild(buttons);
  }
  return box;
}

/** Склад участка: оружие, которое выдают под должность.

    Стойка та же, что у формы начальника, и слова на ней те же: это не
    покупка, а служебное — числится за должностью и возвращается вместе
    с ней. Разница одна: за формой ходит кресло, а за оружием — смена. */
function armouryBox(armoury) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Склад · " + (armoury.post || "служба");
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = "Оружие выдают под должность: продать, переслать или "
    + "спрятать его нельзя, а при уходе со службы оно вернётся на склад "
    + "само.";
  box.appendChild(note);

  (armoury.rack || []).forEach((one) => box.appendChild(rackRow(one)));
  return box;
}

/** Строка стойки: вещь, где она сейчас и кнопка. */
function rackRow(one) {
  const row = document.createElement("article");
  row.className = "neighbour" + (one.taken ? "" : " away");
  const line = document.createElement("header");
  line.className = "neighbour-head";
  const name = document.createElement("span");
  name.className = "neighbour-name";
  if (one.picture) {
    const face = picture(one.picture, one.title, one.icon);
    face.className = "npc-face";
    name.appendChild(face);
  }
  name.appendChild(document.createTextNode(" " + one.title));
  const where = document.createElement("span");
  where.className = "neighbour-clan";
  where.textContent = one.where;
  line.append(name, where);
  row.appendChild(line);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (one.taken) {
    buttons.appendChild(
      button("Сдать", {
        secondary: true,
        onClick: () => policeAction({ action: "hand_kit", item: one.code }),
      })
    );
  } else {
    buttons.appendChild(
      button("Получить", {
        onClick: () => policeAction({ action: "take_kit", item: one.code }),
      })
    );
  }
  row.appendChild(buttons);
  return row;
}

/** Кабинет: склад на пятнадцать ячеек — тот же, что у семьи.

    Полки, лист вещи и выбор из рюкзака взяты у особняка целиком: склад
    и есть тот же склад, и рисовать его вторым способом значило бы
    рассказывать про износ и полки дважды. */
function officeStoreBox(office) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Склад кабинета · " + (office.store || []).length
    + " из " + office.slots;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = "Кабинет один на город: кладёт и забирает начальник. "
    + "Форму сюда не кладут — она и так числится за креслом.";
  box.appendChild(note);

  box.appendChild(
    shelfGrid({
      slots: office.slots,
      items: office.store || [],
      title: (one) => one.title + (one.by ? " · положил " + one.by : ""),
      onThing: (one) =>
        openThingSheet({
          thing: one,
          note:
            (one.by ? "Положил " + one.by : "Вещь кабинета")
            + (one.when ? " · " + one.when : ""),
          onTake: (thing) =>
            policeAction({ action: "unstash", stored: thing.id }),
        }),
      onFree: () =>
        openPickSheet({
          bag: office.bag || [],
          free: office.free,
          note: "Свободных ячеек: " + office.free,
          onPick: (one) => policeAction({ action: "stash", item_id: one.id }),
        }),
    })
  );
  return box;
}

/** Служба в полиции: три ступени, и берут на них здесь, а не в агентстве. */
function dutyJobsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Служба в полиции";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = "Форму выдают здесь: тест агентства заменила академия. "
    + "Начинают патрульным, дальше — по стажу.";
  box.appendChild(note);

  data.jobs.forEach((one) => {
    // Своя рамка, а не `.case`: дело в дежурной части и место на
    // службе — разные вещи, и общий класс однажды уже их перепутал
    const row = document.createElement("article");
    row.className = "duty" + (one.mine ? " mine" : "");
    const line = document.createElement("header");
    line.className = "case-head";
    const who = document.createElement("span");
    who.className = "case-who";
    who.textContent = one.emoji + " " + one.title + (one.mine ? " · твоё" : "");
    const pay = document.createElement("span");
    pay.className = "case-sum";
    pay.textContent = one.pay_text + "/нед";
    line.append(who, pay);
    row.appendChild(line);

    const said = document.createElement("p");
    said.className = "case-note";
    said.textContent = [
      one.months_text,
      one.limited
        ? "мест " + one.seats + ", занято " + one.taken
        : "мест сколько угодно",
      one.note,
    ].filter(Boolean).join(" · ");
    row.appendChild(said);

    if (one.appointed && !one.mine) {
      // Кресло начальника не занимают: подают заявку, а сажает мэр
      const buttons = document.createElement("div");
      buttons.className = "thing-buttons";
      buttons.appendChild(
        button(one.bid ? "Отозвать заявку" : "Подать заявку", {
          disabled: !one.can_bid && !one.bid,
          hint: one.lacks || "Сюда не подают.",
          onClick: () => policeAction({
            action: one.bid ? "unbid" : "bid", job: one.code,
          }),
        })
      );
      row.appendChild(buttons);
    } else if (one.can_take) {
      const buttons = document.createElement("div");
      buttons.className = "thing-buttons";
      buttons.appendChild(
        button("Устроиться", {
          onClick: () => policeAction({ action: "hire", job: one.code }),
        })
      );
      row.appendChild(buttons);
    } else if (one.lacks && !one.mine) {
      const why = document.createElement("p");
      why.className = "case-note";
      why.textContent = one.lacks;
      row.appendChild(why);
    }
    box.appendChild(row);
  });
  return box;
}

async function policeAction(payload) {
  if (policeBusy) return;
  policeBusy = true;
  try {
    const data = await post("api/police", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    renderPolice(data);
  } catch (error) {
    popup("Участок", error.message);
    await loadPolice();
  } finally {
    policeBusy = false;
  }
}

/** Срок: сколько сидеть и в который раз взяли. */
function jailBox(term) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🚔 Ты сидишь";
  box.appendChild(head);
  const said = document.createElement("p");
  said.className = "screen-note";
  said.textContent = "До освобождения " + clockText(term.left)
    + ". " + (term.head || "Отсидка " + term.times + "-я")
    + ". Из тюрьмы не выходят.";
  box.appendChild(said);
  return box;
}

/** Свои дела: по какому написать заявление и где забрать деньги. */
/** Ордер на самого игрока и повинная.
 *
 * Свой ордер видит каждый, а не только значок: сводка по городу — дело
 * полиции, а свой ордер — своё. Сдаются ногами, поэтому кнопка живая
 * только в самом участке: прийти с повинной — это прийти. */
function warrantBox(warrant) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🚨 На тебя ордер · "
    + warrant.cases + " " + plural(warrant.cases, "дело", "дела", "дел");
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  const lines = [
    "Задержать тебя может любой сотрудник, пока ордер жив: "
      + leftText(warrant.left) + ".",
  ];
  if (warrant.loot) {
    lines.push("По делам числится " + num(warrant.loot) + " 💰.");
  }
  if (warrant.jailed) {
    lines.push("Ты уже сидишь — сдаваться не в чем.");
  } else {
    lines.push(
      "Придёшь сам — сядешь на " + spell(warrant.term)
        + " вместо полного срока, а награбленное вернётся хозяину."
    );
  }
  note.textContent = lines.join(" ");
  box.appendChild(note);

  if (!warrant.jailed) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Сдаться", {
        disabled: !warrant.at_station,
        onClick: () => policeAction({ action: "surrender" }),
      })
    );
    box.appendChild(buttons);
  }
  return box;
}

function myCasesBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Твои дела";
  box.appendChild(head);

  if (data.owed) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Забрать " + num(data.owed) + " 💰", {
        onClick: () => policeAction({ action: "collect" }),
      })
    );
    box.appendChild(buttons);
  }
  data.mine.forEach((one) => box.appendChild(caseCard(one, true)));
  return box;
}

function caseCard(one, mine) {
  const box = document.createElement("article");
  box.className = "case" + (one.arrested ? " closed" : "");

  const head = document.createElement("header");
  head.className = "case-head";
  const who = document.createElement("span");
  who.className = "case-who";
  // Названия домов лежат в именительном: «нападение в бар» читалось бы
  // хуже, чем дом отдельной строкой ниже
  who.textContent = mine ? "Нападение" : one.suspect + " → " + one.victim;
  const sum = document.createElement("span");
  sum.className = "case-sum";
  sum.textContent = one.loot ? "−" + num(one.loot) + " 💰" : "без потерь";
  head.append(who, sum);
  box.appendChild(head);

  const said = document.createElement("p");
  said.className = "case-note";
  said.textContent = [
    one.at,
    one.place_title,
    one.arrested ? "задержан" : one.filed ? "в розыске" : "без заявления",
    one.repaid ? "деньги возвращены" : "",
  ].filter(Boolean).join(" · ");
  box.appendChild(said);

  if (one.can_file) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Написать заявление", {
        onClick: () => policeAction({ action: "report", case: one.id }),
      })
    );
    box.appendChild(buttons);
  }
  return box;
}

/** Норма недели и копилка участка. */
function dutyWeekBox(data) {
  const week = data.week || {};
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Дежурная часть";
  box.appendChild(head);
  box.appendChild(
    paperRows([
      ["Нападений за неделю", String(week.attacks || 0)],
      ["Задержаний", (week.arrests || 0) + " из " + (week.target || 0)],
      ["В копилке", num(data.vault || 0) + " 💰"],
      ["На службе", String(data.officers || 0)],
    ])
  );
  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = week.done
    ? "Норма выполнена: к копилке добавится " + num(week.bonus || 0)
      + " 💰, и всё разделится поровну в понедельник."
    : "Норма — половина нападений за неделю. Выполните — к копилке "
      + num(week.bonus || 0) + " 💰, и она разделится поровну.";
  box.appendChild(said);
  return box;
}

/** Розыск: по кому выписан ордер. */
function wantedBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "В розыске";
  box.appendChild(head);
  data.wanted.forEach((one) => {
    const row = document.createElement("article");
    row.className = "case wanted";
    const line = document.createElement("header");
    line.className = "case-head";
    const who = document.createElement("span");
    who.className = "case-who";
    who.textContent = "🔎 " + one.name;
    const sum = document.createElement("span");
    sum.className = "case-sum";
    sum.textContent = num(one.loot) + " 💰";
    line.append(who, sum);
    row.appendChild(line);
    const said = document.createElement("p");
    said.className = "case-note";
    said.textContent = "Дел: " + one.cases
      + ". Задержать можно там, где он стоит.";
    row.appendChild(said);
    box.appendChild(row);
  });
  return box;
}

/** Все нападения города: сводка, которую видит только значок. */
function dutyBoardBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Нападения";
  box.appendChild(head);
  if (!data.cases.length) {
    const said = document.createElement("p");
    said.className = "screen-note";
    said.textContent = "В городе тихо.";
    box.appendChild(said);
    return box;
  }
  data.cases.forEach((one) => box.appendChild(caseCard(one, false)));
  return box;
}

// ---------- вид изнутри ----------
//
// С карты у дома видно одну дверь, а всё остальное время боец проводит
// внутри. Картинку вешает не вёрстка, а локация: один экран обслуживает
// по несколько домов — клуб и казино, пять разных прилавков, — и что
// показывать, знает только то место, где боец сейчас стоит.

// ---------- мафия: особняк и своя семья ----------
//
// Два экрана и одно окно. Особняк — про весь город: завести клан,
// посмотреть чужие, постучаться. Вкладка «Клан» — про свою семью:
// чины, заявки и кнопки старших. Окно — про приглашение: его показывают
// при входе в игру, потому что позвали однажды, и ответить надо один раз.
//
// Страница здесь ничего не решает и ничего не досчитывает: кого можно
// выгнать, кого назначить и сколько осталось мест — всё приходит с
// сервера готовым. Спрятанная кнопка обходится запросом мимо интерфейса,
// поэтому прятать её — не защита, а вежливость.

let mafiaBusy = false;
let clanBusy = false;
// Особняк в два колена: список кланов города и открытый клан. `mafiaOpen`
// — номер открытого клана, ноль значит список. Внутри клана свои вкладки
let mafiaOpen = 0;
let clanTab = "family";
const CLAN_TABS = [
  ["family", "👔 Состав"],
  ["estate", "💼 Имущество"],
  ["settings", "⚙️ Настройки"],
];
// Последний ответ про свою семью и открыто ли её окно: состав правят из
// карточки, и после каждой кнопки окно надо перерисовать
let clanData = null;
let clanSheetOpen = false;
// Знак, выбранный в форме создания, и имя, если игрок его уже написал:
// подставлять имя знака поверх набранного нельзя
let signPicked = "";
let nameTyped = "";
// Последний ответ особняка: по нему перерисовывается решётка знаков
let mansionData = null;
// Какое приглашение показываем в окне: их может лежать несколько
let inviteShown = "";
// Своя семья: по ней зажигается вкладка. Чужая карточка её не трогает
let myClan = null;

/** Знак клана для строки — один на всю страницу.
 *
 * Берём его у того, что пришло с сервера: и у строки списка клуба, где
 * семья лежит отдельным полем, и у строки самого клана, где знак стоит
 * в ней же. Признак один на оба случая: есть картинка — есть и семья.
 */
function clanMarks(mark) {
  const marks = [];
  if (!mark || !mark.emblem) return marks;
  const name = mark.name || mark.clan || "";
  const sign = document.createElement("img");
  sign.className = "clan-sign";
  sign.src = mark.emblem;
  sign.alt = name || "Знак клана";
  sign.title = name ? "Клан «" + name + "»" : "Клан";
  marks.push(sign);
  return marks;
}

/** Значок службы: тот же размер и место, что у знака клана.
 *
 * Носить их разом нельзя — служивого в семью не пускают, мафиози на
 * службу не берут, — поэтому у ника всегда стоит либо одно, либо другое.
 */
function serviceMarks(service) {
  const marks = [];
  if (!service || !service.badge) return marks;
  const badge = document.createElement("img");
  badge.className = "clan-sign service-badge";
  badge.src = service.badge;
  badge.alt = service.title || "Значок службы";
  badge.title = service.title || "Служба";
  marks.push(badge);
  return marks;
}

/** Строка бойца в списках клана: класс, знаки, ник, премиум, уровень. */
function clanMemberRow(member, actions) {
  const box = document.createElement("div");
  box.className = "fighter clan-row" + (member.is_self ? " me" : "");

  const face = document.createElement("span");
  face.className = "fighter-class";
  face.textContent = member.fclass ? member.fclass.emoji : "";
  box.appendChild(face);
  clanMarks(member).forEach((mark) => box.appendChild(mark));

  const name = document.createElement("span");
  name.className = "fighter-name";
  name.textContent = member.pro
    ? member.nickname + " " + (member.pro_badge || "💎")
    : member.nickname;
  box.appendChild(name);

  const level = document.createElement("span");
  level.className = "fighter-level";
  level.textContent = "[" + member.level + "]";
  box.appendChild(level);
  box.appendChild(
    cardInfoButton({
      user_id: member.user_id,
      nickname: member.nickname,
      level: member.level,
      fclass: member.fclass,
      pro: Boolean(member.pro),
      badge: member.pro_badge || "",
    })
  );

  if (actions && actions.length) {
    const tools = document.createElement("div");
    tools.className = "clan-tools";
    actions.forEach((one) => tools.appendChild(one));
    box.appendChild(tools);
  }
  return box;
}

// ---------- бар: бармен и его задания ----------
//
// Бармен стоит на картинке интерьера — png с прозрачным фоном, сам себе
// кнопка. Значок над ним говорит, есть ли дело, и по нему видно, стоит
// ли подходить: «!» — предлагает, часы — ждёт, галочка — принимает.
//
// Разговор собирает сервер: страница рисует его текст и кнопки ответов,
// не зная ни одного правила. Какую реплику показать, решает журнал
// заданий, а не браузер.

let barData = null;
let barBusy = false;
// Разговор раскрыт: у бармена, которому нечего сказать, он свёрнут в
// строку — бар всё-таки место, а не диалоговое окно
let barTalking = false;
// На какое дело разговор уже раскрывался сам. Нужно, чтобы «Отойти»
// держалось: без этого бармен с делом на руках раскрывал бы разговор
// заново на той же перерисовке, и отойти от него было бы нельзя
let barSeen = "";

async function loadBar() {
  // Заходим в бар заново — бармен заговаривает первым, даже если в
  // прошлый раз от него отошли
  barSeen = "";
  try {
    const response = await fetch("api/bar", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("tavern-note").textContent = "Бар не открылся.";
      return;
    }
    renderBar(await response.json());
  } catch (error) {
    el("tavern-note").textContent = error.message;
  }
}

async function barAction(payload) {
  if (barBusy) return;
  barBusy = true;
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/bar", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Бар", data.error || "Не получилось.");
      return;
    }
    // «Отойти» сворачивает разговор, всё прочее его продолжает
    barTalking = payload.action !== "bye";
    renderBar(data);
    if (data.card) render(data.card, true);
  } catch (error) {
    popup("Бар", error.message);
  } finally {
    barBusy = false;
  }
}

function renderBar(data) {
  barData = data;
  el("shop-purse-tavern").textContent = "";
  el("shop-purse-tavern").appendChild(purse(data.credits || 0));
  el("tavern-note").textContent =
    data.said || "Задания бармена: " + data.done + " из " + data.total + ".";

  paintBarman(data.npc || {});

  const body = el("tavern-body");
  body.textContent = "";
  // К бармену с делом подходят сами: разговор раскрыт, когда ему есть
  // что сказать, и свёрнут, когда он просто протирает стакан
  const kind = (data.talk || {}).kind;
  // Предложение, вопрос и приёмка раскрываются сами: бармен заговорил
  // первым, и прятать его слова за кнопкой «подойти» незачем. Но ровно
  // один раз на дело: отошёл — значит отошёл
  if (kind !== barSeen && ["offer", "quiz", "ready"].includes(kind)) {
    barTalking = true;
  }
  barSeen = kind;
  if (barTalking) body.appendChild(talkBox(data));
  else body.appendChild(approachBox(data));
  // Дело на руках — это и «взято», и «сделано, осталось сдать»: второе
  // состояние у него же, и прятать карточку в нём значило бы убирать с
  // глаз то самое дело, за которым боец и пришёл к стойке
  const current = (data.quests || []).find(
    (one) => one.state === "taken" || one.state === "ready"
  );
  if (current) body.appendChild(taskBox(current));
}

/** Сам бармен: картинка поверх интерьера и значок дела над ней. */
function paintBarman(npc) {
  const box = el("tavern-npc");
  if (!box) return;
  const pic = el("tavern-npc-pic");
  if (npc.picture && pic.getAttribute("src") !== npc.picture) {
    pic.src = npc.picture;
    pic.alt = npc.name || "Бармен";
  }
  box.classList.toggle("hidden", !npc.picture);
  box.title = npc.hint || npc.name || "Бармен";
  const mark = el("tavern-npc-mark");
  mark.textContent = npc.mark || "";
  mark.classList.toggle("hidden", !npc.mark);
}

/** Свёрнутый разговор: одна строка и кнопка. */
function approachBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = (data.npc || {}).title || "Бармен";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = (data.npc || {}).hint || "Бармен не прочь поговорить.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Подойти к стойке", {
      onClick: () => {
        barTalking = true;
        renderBar(barData);
      },
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Сам разговор: реплика бармена и ответы бойца. */
function talkBox(data) {
  const talk = data.talk || {};
  const box = document.createElement("section");
  box.className = "talk";

  const who = document.createElement("div");
  who.className = "talk-who";
  who.textContent = (data.npc || {}).title || "Бармен";
  box.appendChild(who);

  const text = document.createElement("p");
  text.className = "talk-text";
  text.textContent = talk.text || "";
  box.appendChild(text);

  // Вопрос с номером: по нему видно, сколько ещё осталось
  if (talk.kind === "quiz") {
    const step = document.createElement("p");
    step.className = "talk-step";
    step.textContent = "Вопрос " + (talk.step + 1) + " из " + talk.total;
    box.appendChild(step);
  }
  if (talk.kind === "offer" && talk.quest) {
    box.appendChild(questPrize(talk.quest));
  }

  const replies = document.createElement("div");
  replies.className = "talk-replies";
  (talk.replies || []).forEach((one) => {
    replies.appendChild(
      button(one.text, {
        secondary: one.code === "bye" || one.code === "later",
        onClick: () => sayToBarman(one),
      })
    );
  });
  box.appendChild(replies);
  return box;
}

/** Что обещано за задание: строка под предложением.
 *
 * Награда, бонус, аванс и вещь перечисляются по отдельности, а не
 * складываются в одно число: аванс дают при взятии и он не награда,
 * бонус приходит только за победу, а вещь — это вещь. Сумма одной
 * строкой обещала бы не то, что придёт.
 */
function questPrize(quest) {
  const note = document.createElement("p");
  note.className = "talk-prize";
  note.textContent = quest.task + " · " + rewardWords(quest).join(", ");
  return note;
}

/** Награда задания словами, по частям. */
function rewardWords(quest) {
  const parts = ["+" + quest.exp + " опыта"];
  if (quest.credits) parts.push("+" + num(quest.credits) + " 💰");
  if (quest.win_bonus) {
    parts.push("+" + num(quest.win_bonus) + " 💰 за победу");
  }
  if (quest.advance) {
    parts.push(num(quest.advance) + " 💰 вперёд");
  }
  if (quest.gives) parts.push("вещь вперёд");
  if (quest.gym_pass) parts.push("абонемент вперёд");
  return parts;
}

function sayToBarman(reply) {
  if (reply.code === "bye" || reply.code === "later") {
    barTalking = false;
    barAction({ action: reply.code });
    return;
  }
  barAction({
    action: reply.code,
    quest: reply.quest,
    step: reply.step,
    option: reply.option,
  });
}

/** Что сейчас на руках: задание одной карточкой. */
function taskBox(quest) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Сейчас на руках";
  box.appendChild(head);
  box.appendChild(questCard(quest));
  return box;
}

/** Строка задания: значок состояния, название и что делать.
 *
 * Шесть состояний, и у каждого свой вид. Два замка различаются
 * нарочно: «закрыто уровнем» игрок исправляет ростом, «ждёт своей
 * очереди» — работой, и один серый цвет на оба не сказал бы, что
 * делать.
 */
function questCard(quest) {
  const box = document.createElement("div");
  box.className = "quest quest-" + quest.state + (quest.ready ? " ready" : "");

  const mark = document.createElement("span");
  mark.className = "quest-mark";
  mark.textContent = quest.mark || quest.number;
  box.appendChild(mark);

  const body = document.createElement("div");
  body.className = "quest-body";

  const title = document.createElement("div");
  title.className = "quest-title";
  title.textContent = quest.title;
  body.appendChild(title);

  const task = document.createElement("div");
  task.className = "quest-task";
  task.textContent = quest.task;
  body.appendChild(task);

  const prize = document.createElement("div");
  prize.className = "quest-prize";
  const parts = rewardWords(quest);
  if (quest.state === "locked_level") {
    parts.push("с " + quest.min_level + " уровня");
  } else if (quest.state === "locked_order") {
    parts.push("ждёт своей очереди");
  } else if (quest.ready) {
    parts.push("готово — к бармену");
  }
  prize.textContent = parts.join(" · ");
  body.appendChild(prize);

  box.appendChild(body);
  return box;
}

/** Глава журнала: заголовок с уровнем и пять заданий под ним. */
function chapterBox(chapter) {
  const box = document.createElement("section");
  box.className = "chapter" + (chapter.open ? "" : " shut");

  const head = document.createElement("h2");
  head.className = "chapter-head";
  head.textContent = chapter.title;
  const note = document.createElement("span");
  note.className = "chapter-note";
  note.textContent =
    (chapter.open ? "" : "с " + chapter.level + " уровня · ")
    + chapter.done + " из " + chapter.total;
  head.appendChild(note);
  box.appendChild(head);

  (chapter.quests || []).forEach((one) => box.appendChild(questCard(one)));
  return box;
}

// ---------- журнал заданий в карточке ----------

let questsData = null;

async function loadQuests() {
  try {
    const response = await fetch("api/quests", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) return;
    renderQuests(await response.json());
  } catch (error) {
    el("quests-note").textContent = error.message;
  }
}

function renderQuests(data) {
  questsData = data;
  el("quests-note").textContent =
    "Задания выдаёт " + (data.giver || "бармен") + ". Сдано "
    + data.done + " из " + data.total + ".";
  const list = el("quests-list");
  list.textContent = "";
  // Главами, а не одной лентой: двадцать строк подряд не читаются, а
  // по главам видно, что уже пройдено и к чему готовиться
  const chapters = data.chapters || [];
  if (chapters.length) {
    chapters.forEach((one) => list.appendChild(chapterBox(one)));
    return;
  }
  (data.quests || []).forEach((one) => list.appendChild(questCard(one)));
}

// Длинный отсчёт: от выдвижения до голосования трое суток, и `clockText`
// назвал бы их «4920:00». Единица тут одна, самая крупная из подходящих,
// — как `format_term` на сервере
function longClock(seconds) {
  const left = Math.max(0, seconds);
  if (left >= 86400) {
    const days = Math.round(left / 86400);
    return days + " " + plural(days, "день", "дня", "дней");
  }
  if (left >= 3600) {
    const hours = Math.floor(left / 3600);
    const minutes = Math.floor(left / 60) % 60;
    return hours + " ч" + (minutes ? " " + minutes + " мин" : "");
  }
  return clockText(left);
}

// ---------- выборы мэра ----------
//
// Два места и одно состояние. Экран администрации — про весь цикл:
// кто мэр, какая фаза, кто выдвинулся и с какой программой. Бюллетень —
// лист поверх всего: голосуют не в доме, а везде, и он приходит сам, с
// карточкой. Закрыл лист — в углу остаётся плашка с отсчётом.

let electionData = null;
let ballotState = null;
let ballotPick = 0;
let ballotClosed = false;
let voteTimer = null;
// Плашка сперва показывается целиком, а через пять секунд сворачивается
// в кружок. Голосование не ждёт, пока на него посмотрят, — но и держать
// подпись поверх экрана всё время незачем
let voteSmall = false;
let voteShrink = null;
const VOTE_OPEN_SECONDS = 5;

async function loadElections() {
  try {
    const response = await fetch("api/elections", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("elections-note").textContent = "Администрация не открылась.";
      return;
    }
    const data = await response.json();
    renderElections(data);
    setBallot(data.ballot);
  } catch (error) {
    el("elections-note").textContent = error.message;
  }
}

async function electionAction(payload) {
  try {
    const data = await post("api/elections", payload);
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderElections(data);
    setBallot(data.ballot);
    if (data.said) popup("Администрация", data.said);
  } catch (error) {
    popup("Администрация", error.message);
    await loadElections();
  }
}

function renderElections(data) {
  electionData = data;
  el("shop-purse-elections").textContent = "";
  el("shop-purse-elections").appendChild(purse((data.card || {}).credits || 0));
  el("elections-note").textContent = data.said || data.note || "";

  const body = el("elections-body");
  body.textContent = "";
  body.appendChild(cycleBox(data));
  if (data.city) body.appendChild(purseBox(data.city));
  // Рычаги города видит только мэр: крутит их он. Казну и ленту
  // решений видят все — власть, которой не видно, не власть
  if (data.city && data.is_mayor) {
    body.appendChild(leversBox(data.city));
    body.appendChild(budgetBox(data.city));
    body.appendChild(pardonsBox(data.city));
  }
  if (data.can_nominate) body.appendChild(nominateBox(data));
  // Кресла начальников видит только мэр: назначает он, и список
  // кандидатов со всего города — его бумага, а не общая
  (data.seats || []).forEach((seat) => body.appendChild(seatBox(seat)));
  body.appendChild(candidatesBox(data));
  if (data.city) body.appendChild(deedsBox(data.city));
}

// ---------- город: казна, числа, помилование ----------
//
// Мэр до сих пор распоряжался только креслами. Здесь его кошелёк и его
// рычаги: пять городских чисел, перевод денег между копилками и
// помилование. Каждое решение ложится в ленту внизу экрана — по ней
// город и судит, кого выбирать в следующий раз.

/** Казна города и копилки служб. Пустые копилки на экран не идут. */
function purseBox(city) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🏛 Казна города";
  box.appendChild(head);

  const rows = [
    ["В казне", num(city.vault) + " 💰"],
    ["Жалованье мэра", num(city.salary) + " 💰 в неделю"],
  ];
  (city.purses || []).forEach((one) => {
    if (one.code === "city" || !one.vault) return;
    rows.push(["Копилка «" + one.title + "»", num(one.vault) + " 💰"]);
  });
  box.appendChild(paperRows(rows));

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = "В казну идёт десятая часть со всех городских сборов. "
    + "Копилки служб в понедельник делят между служащими, казну — нет.";
  box.appendChild(note);
  return box;
}

/** Пять чисел города: поле с вилкой и кнопка на каждое. */
function leversBox(city) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🎚 Числа города";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = "Каждое число меняют не чаще раза в неделю: "
    + "решение мэра должно держаться и быть видным всем.";
  box.appendChild(note);

  (city.levers || []).forEach((one) => {
    const part = document.createElement("article");
    part.className = "lever";
    const name = document.createElement("h3");
    name.className = "lever-name";
    name.textContent = one.title;
    part.appendChild(name);

    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = one.note + " Сейчас " + num(one.value) + " " + one.unit
      + ", вилка " + num(one.low) + "–" + num(one.high) + " " + one.unit + ".";
    part.appendChild(said);

    const line = document.createElement("div");
    line.className = "sell-line";
    const field = document.createElement("input");
    field.className = "sell-price";
    field.type = "number";
    field.min = String(one.low);
    field.max = String(one.high);
    // Шаг поля по тому, чем число мерят: часы ходят по одному, проценты
    // по десятку, деньги по сотне
    field.step = { "ч": "1", "%": "10" }[one.unit] || "100";
    field.value = String(one.value);
    field.disabled = Boolean(one.locked);
    const unit = document.createElement("span");
    unit.className = "thing-note";
    unit.textContent = one.unit;
    line.append(field, unit);
    line.appendChild(
      button("Назначить", {
        disabled: Boolean(one.locked),
        hint: one.locked
          ? "Это число уже меняли на этой неделе."
          : "",
        onClick: () => electionAction({
          action: "fee",
          code: one.code,
          value: Number(field.value || one.value),
        }),
      })
    );
    part.appendChild(line);
    box.appendChild(part);
  });
  return box;
}

/** Перевод между копилками: откуда, куда и сколько. Раз в неделю. */
function budgetBox(city) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "💼 Городские деньги";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = city.moves_left
    ? "Перевод один в неделю: деньги служб делят в понедельник, и "
      + "перекладывать их до самого дележа значило бы решать за людей."
    : "Перевод на этой неделе уже был. Решение держится.";
  box.appendChild(note);

  const purses = (city.purses || []).slice();
  const picker = (id, caption) => {
    const list = document.createElement("select");
    list.className = "field-input";
    list.id = id;
    purses.forEach((one) => {
      const pick = document.createElement("option");
      pick.value = one.code;
      pick.textContent = one.title + " · " + num(one.vault) + " 💰";
      list.appendChild(pick);
    });
    list.disabled = !city.moves_left;
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = caption;
    box.append(said, list);
    return list;
  };
  const source = picker("city-money-from", "Откуда");
  const target = picker("city-money-to", "Куда");
  if (purses.length > 1) target.selectedIndex = 1;

  const line = document.createElement("div");
  line.className = "sell-line";
  const amount = document.createElement("input");
  amount.className = "sell-price";
  amount.id = "city-money-sum";
  amount.type = "number";
  amount.min = "1";
  amount.step = "100";
  amount.placeholder = "сколько";
  amount.disabled = !city.moves_left;
  const unit = document.createElement("span");
  unit.className = "thing-note";
  unit.textContent = "💰";
  line.append(amount, unit);
  line.appendChild(
    button("Перевести", {
      disabled: !city.moves_left,
      hint: city.moves_left ? "" : "Перевод на этой неделе уже был.",
      onClick: () => electionAction({
        action: "budget",
        from: source.value,
        to: target.value,
        amount: Number(amount.value || 0),
      }),
    })
  );
  box.appendChild(line);
  return box;
}

/** Помилование: кого ищут, кто сидит и сколько прощений осталось. */
function pardonsBox(city) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🕊 Помилование";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = city.pardons_left
    ? "Осталось на этой неделе: " + city.pardons_left + ". "
      + "Снимает ордера и открывает камеру. Привод остаётся, "
      + "и деньги по делу никто не возвращает."
    : "Помилований на этой неделе больше нет.";
  box.appendChild(note);

  const people = city.pardon_list || [];
  if (!people.length) {
    const empty = document.createElement("p");
    empty.className = "screen-note";
    empty.textContent = "Миловать некого: никого не ищут и никто не сидит.";
    box.appendChild(empty);
    return box;
  }
  people.forEach((one) => {
    const row = document.createElement("div");
    row.className = "bracket-side";
    const name = document.createElement("span");
    name.className = "bracket-name";
    const parts = [];
    if (one.cases) {
      parts.push(one.cases + " "
        + plural(one.cases, "дело", "дела", "дел"));
    }
    if (one.left) parts.push("в камере " + longClock(one.left));
    if (one.court) parts.push("приговор суда");
    name.textContent = one.name
      + (parts.length ? " · " + parts.join(" · ") : "");
    row.appendChild(name);
    const free = button("Помиловать", {
      disabled: Boolean(one.court) || !city.pardons_left,
      hint: one.court
        ? "Это приговор суда: мэр его не отменяет."
        : (city.pardons_left ? "" : "Помилований на этой неделе больше нет."),
      onClick: () => electionAction({ action: "pardon", user: one.user_id }),
    });
    free.classList.add("btn-small");
    row.appendChild(free);
    box.appendChild(row);
  });
  return box;
}

/** Лента решений мэра: что он нарешал и когда. Видят все. */
function deedsBox(city) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "📜 Решения мэра";
  box.appendChild(head);

  const deeds = city.deeds || [];
  if (!deeds.length) {
    const empty = document.createElement("p");
    empty.className = "screen-note";
    empty.textContent = "Пока ничего не решали.";
    box.appendChild(empty);
    return box;
  }
  const titles = {
    rule: "Число города",
    budget: "Перевод денег",
    pardon: "Помилование",
    salary: "Жалованье мэра",
  };
  deeds.forEach((one) => {
    const row = document.createElement("article");
    row.className = "deed-line";
    const line = document.createElement("header");
    line.className = "deed-head";
    const what = document.createElement("span");
    what.className = "deed-what";
    what.textContent = titles[one.kind] || one.kind;
    const when = document.createElement("span");
    when.className = "deed-when";
    when.textContent = longClock(one.ago) + " назад";
    line.append(what, when);
    row.appendChild(line);
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = [
      one.who || one.note,
      one.amount ? num(one.amount) + " 💰" : "",
    ].filter(Boolean).join(" · ");
    row.appendChild(said);
    box.appendChild(row);
  });
  return box;
}

/** Кресло начальника: кто сидит, кто подал и за сколько посадить.
 *
 * Жалованье тут не кнопка, а поле: вилка широкая, и называет число мэр.
 * Поле заполнено тем, что платят сейчас, — чаще всего менять его и не
 * нужно.
 */
function seatBox(seat) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = seat.emoji + " " + seat.title;
  box.appendChild(head);

  box.appendChild(
    paperRows([
      ["Дом", seat.place_title],
      ["Образование", seat.education],
      ["Вилка", seat.pay_text + " в неделю"],
      [
        "Сейчас в кресле",
        seat.holder.name
          ? seat.holder.name + " · " + num(seat.holder.salary) + " 💰"
          : "пусто",
      ],
    ])
  );

  const line = document.createElement("div");
  line.className = "sell-line";
  const pay = document.createElement("input");
  pay.className = "sell-price";
  pay.type = "number";
  pay.min = String(seat.pay_min);
  pay.max = String(seat.pay_max);
  pay.step = "100";
  pay.value = String(seat.holder.salary || seat.pay_min);
  const label = document.createElement("span");
  label.className = "thing-note";
  label.textContent = "💰 в неделю";
  line.append(pay, label);
  box.appendChild(line);

  const people = seat.candidates || [];
  if (!people.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent =
      "Назначать некого: заявок нет, и диплома такого ни у кого в городе нет.";
    box.appendChild(empty);
    return box;
  }

  const asked = people.some((one) => one.asked);
  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = asked
    ? "Подали заявку:"
    : "Заявок нет, поэтому город показывает всех с нужным дипломом:";
  box.appendChild(note);

  people.forEach((one) => {
    const row = document.createElement("div");
    row.className = "bracket-side";
    const name = document.createElement("span");
    name.className = "bracket-name";
    name.textContent = one.name + " · " + one.level + " ур. · "
      + one.months + " мес";
    row.appendChild(name);
    const take = button("Назначить", {
      disabled: Boolean(one.lacks),
      hint: one.lacks || "",
      onClick: () => electionAction({
        action: "appoint",
        job: seat.code,
        user: one.user_id,
        salary: Number(pay.value || seat.pay_min),
      }),
    });
    take.classList.add("btn-small");
    row.appendChild(take);
    box.appendChild(row);
  });
  return box;
}

/** Где сейчас цикл: фаза, отсчёт и кто в кресле. */
function cycleBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = data.phase_title;
  box.appendChild(head);
  box.appendChild(
    paperRows([
      ["Мэр города", data.mayor.name || "кресло пустует"],
      ["Кандидатов", String(data.total)],
      ["До конца этапа", longClock(data.seconds_left)],
    ])
  );
  return box;
}

/** Бланк выдвижения: программа и кнопка. Регистрация автоматическая. */
function nominateBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Выдвинуть кандидатуру";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = "Программу можно не писать — выдвинут и так. "
    + "Сядешь в тюрьму до субботы — снимут.";
  box.appendChild(note);

  const area = document.createElement("textarea");
  area.className = "program";
  area.id = "election-program";
  area.rows = 4;
  area.maxLength = data.program_max;
  area.placeholder = "Предвыборная программа (до " + data.program_max + " знаков)";
  box.appendChild(area);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Выдвинуться", {
      onClick: () =>
        electionAction({ action: "nominate", program: area.value }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Кандидаты с программами, а в подсчёт — ещё и с числом голосов. */
function candidatesBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Кандидаты";
  box.appendChild(head);
  if (!data.candidates.length) {
    const said = document.createElement("p");
    said.className = "screen-note";
    said.textContent = "Пока никого.";
    box.appendChild(said);
    return box;
  }
  // Пока голосуют, голоса рядом с именами — это расклад, а не итог, и
  // называть его итогом нельзя: до конца голосования он ещё поменяется
  if (data.tally_shown && !data.counting) {
    const said = document.createElement("p");
    said.className = "screen-note";
    said.textContent = "Голосование идёт, счёт меняется. "
      + "До конца " + longClock(data.seconds_left) + ".";
    box.appendChild(said);
  }
  // Первым идёт тот, за кого отдали больше: по списку читают расклад,
  // а не алфавит
  const rows = data.tally_shown
    ? data.candidates.slice().sort((a, b) => b.votes - a.votes)
    : data.candidates;
  rows.forEach((one) => {
    const row = document.createElement("article");
    row.className = "candidate"
      + (one.user_id === data.mine ? " picked" : "")
      + (data.standing && one.user_id === (data.card || {}).user_id ? " mine" : "");
    const line = document.createElement("header");
    line.className = "candidate-head";
    const name = document.createElement("span");
    name.className = "candidate-name";
    name.textContent = (one.user_id === data.mine ? "✅ " : "") + one.name;
    line.appendChild(name);
    if (data.tally_shown) {
      const votes = document.createElement("span");
      votes.className = "candidate-votes";
      votes.textContent = one.votes + " " + plural(
        one.votes, "голос", "голоса", "голосов"
      );
      line.appendChild(votes);
    }
    row.appendChild(line);
    if (one.program) {
      const said = document.createElement("p");
      said.className = "candidate-program";
      said.textContent = one.program;
      row.appendChild(said);
    }
    box.appendChild(row);
  });
  return box;
}

// ---------- бюллетень и плашка в углу ----------

function setBallot(ballot) {
  if (!ballot) return;
  const was = ballotState;
  ballotState = ballot;
  // Новое голосование — лист снова открываем: прошлый раз закрывали не
  // этот, а тот, которого уже нет
  if (!was || was.day !== ballot.day) {
    ballotClosed = false;
    ballotPick = 0;
  }
  // Плашку разворачиваем, когда есть что сказать нового: началось
  // голосование или голос только что отдан. Дальше она свернётся сама
  const news = !was || was.day !== ballot.day
    || Boolean(was.mine) !== Boolean(ballot.mine)
    || Boolean(was.shown) !== Boolean(ballot.shown);
  if (news && ballot.shown) openVoteChip();
  paintVoteChip();
  if (ballot.shown && !ballotClosed) openBallot();
  else el("ballot-veil").classList.add("hidden");
}

function openBallot() {
  const ballot = ballotState;
  if (!ballot || !ballot.shown) return;
  ballotClosed = false;
  el("ballot-veil").classList.remove("hidden");
  el("ballot-head").textContent = "🗳 Выборы мэра";

  const list = el("ballot-list");
  list.textContent = "";
  const buttons = el("ballot-buttons");
  buttons.textContent = "";

  if (ballot.mine) {
    // Проголосовал — показываем отметку, а не второй бланк
    const chosen = ballot.candidates.find((one) => one.user_id === ballot.mine);
    el("ballot-note").textContent = "Твой голос отдан. Передумать нельзя.";
    const row = document.createElement("div");
    row.className = "ballot-row picked";
    row.textContent = "✅ " + ((chosen && chosen.name) || "кандидат");
    list.appendChild(row);
    buttons.appendChild(button("Закрыть", { onClick: () => closeBallot() }));
    return;
  }

  el("ballot-note").textContent =
    "Голос один, передумать нельзя. До конца голосования "
    + longClock(ballot.seconds_left) + ".";
  ballot.candidates.forEach((one) => {
    const row = document.createElement("label");
    row.className = "ballot-row" + (ballotPick === one.user_id ? " on" : "");
    const dot = document.createElement("input");
    dot.type = "radio";
    dot.name = "ballot";
    dot.value = String(one.user_id);
    dot.checked = ballotPick === one.user_id;
    dot.addEventListener("change", () => {
      ballotPick = one.user_id;
      openBallot();
    });
    const text = document.createElement("span");
    text.textContent = one.name;
    row.append(dot, text);
    list.appendChild(row);
  });

  buttons.appendChild(
    button("Проголосовать", {
      disabled: !ballotPick,
      hint: "Сначала выбери кандидата.",
      onClick: () => electionAction({ action: "vote", user: ballotPick }),
    })
  );
  buttons.appendChild(button("Позже", { onClick: () => closeBallot() }));
}

function closeBallot() {
  ballotClosed = true;
  el("ballot-veil").classList.add("hidden");
  paintVoteChip();
}

/** Развернуть плашку и завести отсчёт до кружка. */
function openVoteChip() {
  voteSmall = false;
  if (voteShrink) clearTimeout(voteShrink);
  voteShrink = setTimeout(() => {
    voteShrink = null;
    voteSmall = true;
    paintVoteChip();
  }, VOTE_OPEN_SECONDS * 1000);
}

// Плашка в левом нижнем углу: идут выборы и сколько ещё идти. Висит
// поверх любого экрана — голосование не ждёт, пока на него посмотрят, —
// но через пять секунд сворачивается в кружок, чтобы не закрывать
// собой то, на что человек смотрит. Зелёный — голос отдан, серый — нет
function paintVoteChip() {
  const chip = el("vote-chip");
  const ballot = ballotState;
  const shown = Boolean(ballot && ballot.shown);
  chip.classList.toggle("hidden", !shown);
  if (!shown) {
    if (voteShrink) clearTimeout(voteShrink);
    voteShrink = null;
    return;
  }
  const voted = Boolean(ballot.mine);
  chip.classList.toggle("done", voted);
  chip.classList.toggle("mini", voteSmall);
  chip.title = voted ? "Голос отдан" : "Идут выборы мэра";
  if (voteSmall) {
    chip.textContent = "🗳";
    return;
  }
  chip.textContent = (voted ? "🗳 Голос отдан · " : "🗳 Идут выборы · ")
    + longClock(ballot.seconds_left);
}

function startVoteClock() {
  if (voteTimer) return;
  voteTimer = setInterval(() => {
    if (!ballotState || !ballotState.shown) return;
    ballotState.seconds_left -= 1;
    if (ballotState.seconds_left <= 0) {
      // Время вышло: что теперь с выборами, знает сервер
      loadBallot();
      return;
    }
    paintVoteChip();
  }, 1000);
}

async function loadBallot() {
  try {
    const response = await fetch("api/elections", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) return;
    const data = await response.json();
    setBallot(data.ballot);
  } catch (error) {
    // Молча: плашка в углу не повод показывать окно с ошибкой
  }
}

// ---------- турнирная арена: недельный плей-офф ----------

let arenaData = null;
let arenaTimer = null;
let arenaClock = null;

async function openArena() {
  showTab("arena");
}

function armArenaPoll() {
  stopArenaPoll();
  // Круги идут по часам, и развязку чужого боя приносит тот же ответ:
  // пока на арену смотрят — спрашиваем раз в пять секунд
  arenaTimer = setInterval(loadArena, 5000);
  arenaClock = setInterval(tickArena, 1000);
}

function stopArenaPoll() {
  if (arenaTimer) clearInterval(arenaTimer);
  if (arenaClock) clearInterval(arenaClock);
  arenaTimer = null;
  arenaClock = null;
}

async function loadArena() {
  try {
    const response = await fetch("api/arena", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Арена не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderArena(data);
  } catch (error) {
    el("arena-note").textContent = error.message;
  }
}

async function arenaAction(payload) {
  try {
    const data = await post("api/arena", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    renderArena(data);
  } catch (error) {
    popup("Арена", error.message);
    await loadArena();
  }
}

function renderArena(data) {
  arenaData = data;
  el("arena-note").textContent = data.said || data.note || "";
  el("shop-purse-arena").textContent = "";
  el("shop-purse-arena").appendChild(purse(data.credits || 0));
  const body = el("arena-body");
  body.textContent = "";

  body.appendChild(arenaHeadBox(data));
  // Свой бой — первым делом: на него выходят, и у выхода есть срок
  if (data.my_match) body.appendChild(myMatchBox(data));
  if ((data.rounds || []).length) body.appendChild(bracketBoard(data));
  else if ((data.players || []).length) body.appendChild(signedBox(data));
}

/** Шапка: пора, часы, призовой фонд и кнопка записи. */
function arenaHeadBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🏆 " + data.phase_title;
  box.appendChild(head);

  const rows = [
    ["Взнос", num(data.entry) + " 💰"],
    ["Записались", String(data.signed)],
    ["Призовой фонд", num(data.pot) + " 💰 · клуб добавляет "
      + data.club_share + "%"],
    ["Победителю", num(data.prizes.winner) + " 💰"],
    ["Второму месту", num(data.prizes.runner) + " 💰"],
  ];
  if (data.until > 0) {
    rows.push([arenaWhen(data), fullClock(Math.max(0, data.until - nowSec()))]);
  }
  box.appendChild(paperRows(rows));

  if (data.phase === "open") {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button(data.joined ? "Ты в списке" : "Записаться · " + num(data.entry) + " 💰", {
        disabled: !data.can_join,
        hint: data.joined
          ? "Ты уже записан: жди гонга."
          : "Не хватает кредитов на взнос.",
        onClick: () => arenaAction({ action: "join" }),
      })
    );
    box.appendChild(buttons);
  }
  return box;
}

function arenaWhen(data) {
  if (data.phase === "open") return "Запись закроется через";
  if (data.phase === "seeding") return "Первый бой через";
  if (data.phase === "done") return "Следующая запись через";
  return "Круг идёт";
}

/** Свой бой: соперник, часы выхода и кнопка. */
function myMatchBox(data) {
  const match = data.my_match;
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "⚔️ Твой бой";
  box.appendChild(head);

  const you = match.red && match.red.you ? match.red : match.blue;
  const rival = match.red && match.red.you ? match.blue : match.red;
  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = rival
    ? "Соперник: " + rival.name + " · " + rival.level + " ур."
    : "Соперника нет — проходишь дальше без боя.";
  box.appendChild(said);

  if (!rival) return box;
  if (match.state === "live") {
    const live = document.createElement("p");
    live.className = "thing-note";
    live.textContent = "Бой идёт: вкладка «Клуб», раздел «Бои».";
    box.appendChild(live);
    return box;
  }

  const clock = document.createElement("div");
  clock.className = "shift-clock arena-clock";
  clock.dataset.until = String(nowSec() + (match.left || 0));
  clock.textContent = fullClock(match.left || 0);
  box.appendChild(clock);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = (you && you.ready)
    ? "Ты вышел. Ждём соперника: не выйдет — проходишь ты."
    : "Выйти на бой нужно за " + Math.round(match.confirm / 60)
      + " мин: не вышел — проходит соперник.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("🥊 Выйти на бой", {
      disabled: Boolean(you && you.ready) || !match.left,
      hint: you && you.ready ? "Ты уже вышел." : "Время вышло.",
      onClick: () => arenaAction({ action: "ready" }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Доска плей-офф: круг — колонка, слева направо, финал золотой.
 *
 * Прежде круги шли списком сверху вниз, и переход рисовался одним
 * цветом: дерево в ширину телефона не помещается. Оно и не помещается —
 * зато ездит вбок, и тогда видно главное, чего список не показывал:
 * откуда боец пришёл и куда ведёт его следующая линия.
 */
function bracketBoard(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🥊 Плей-офф";
  box.appendChild(head);

  const board = document.createElement("div");
  board.className = "bracket-board";
  // Финал — круг с одной парой, и неважно, который он по счёту:
  // в турнире на двоих финал и есть первый круг
  (data.rounds || []).forEach((round) => {
    board.appendChild(
      bracketColumn(round, round.matches.length === 1, data)
    );
  });
  box.appendChild(board);
  // Доска открывается там, где дело: на своей паре, а у доигранного
  // турнира — на финале. Иначе человек листал бы её вбок за собой
  requestAnimationFrame(() => showOnBoard(board, data));
  return box;
}

/** Подвинуть доску к своей паре, а у доигранного турнира — к финалу. */
function showOnBoard(board, data) {
  const mine = board.querySelector(".bracket.mine");
  const target = (mine || (data.champion
    ? board.querySelector(".bracket-col.final")
    : null));
  if (!target) return;
  const column = target.closest(".bracket-col");
  if (!column) return;
  const shift = column.getBoundingClientRect().left
    - board.getBoundingClientRect().left;
  board.scrollLeft = Math.max(0, board.scrollLeft + shift - 8);
}

/** Колонка круга: заголовок с часом и пары, растянутые поровну.
 *
 * Поровну — чтобы пара следующего круга сама встала против середины
 * своих двух. Тогда локти между колонками рисует рамка псевдоэлемента,
 * а не счёт пикселей в JS.
 */
function bracketColumn(round, last, data) {
  const col = document.createElement("div");
  col.className = "bracket-col" + (last ? " final" : "");

  const head = document.createElement("div");
  head.className = "bracket-col-head";
  const title = document.createElement("span");
  title.className = "bracket-col-title";
  title.textContent = round.title;
  const at = document.createElement("span");
  at.className = "bracket-col-at";
  at.textContent = round.at_text;
  head.append(title, at);
  col.appendChild(head);

  const cells = document.createElement("div");
  cells.className = "bracket-cells";
  round.matches.forEach((match) => {
    const cell = document.createElement("div");
    cell.className = "bracket-cell";
    // Кубок стоит над финальной парой: за него и дерутся
    if (last) {
      const cup = document.createElement("div");
      cup.className = "bracket-cup";
      cup.textContent = "🏆";
      cell.appendChild(cup);
    }
    cell.appendChild(matchCard(match));
    if (match.bye) {
      const bye = document.createElement("p");
      bye.className = "bracket-bye";
      bye.textContent = "Без боя";
      cell.appendChild(bye);
    }
    // Записка судьи — всё, кроме «без боя»: про это уже сказал ярлык
    if (match.note && !match.bye) {
      const note = document.createElement("p");
      note.className = "bracket-note";
      note.textContent = match.note;
      cell.appendChild(note);
    }
    if (last && data.champion) {
      const champ = document.createElement("p");
      champ.className = "bracket-champ";
      champ.textContent = "Победитель — " + data.champion.name;
      cell.appendChild(champ);
    }
    cells.appendChild(cell);
  });
  col.appendChild(cells);
  return col;
}

/** Пара: двое друг под другом, у каждого клетка исхода. */
function matchCard(match) {
  const card = document.createElement("article");
  card.className = "bracket" + (match.mine ? " mine" : "");
  [match.red, match.blue].forEach((side) => {
    card.appendChild(bracketSide(side, match));
  });
  return card;
}

/** Строка пары: имя и клетка — галка, крест или уровень. */
function bracketSide(side, match) {
  const line = document.createElement("div");
  line.className = "bracket-side"
    + (side && side.won ? " won" : "")
    + (side && side.out ? " out" : "")
    + (side && side.you ? " you" : "");
  const name = document.createElement("span");
  name.className = "bracket-name";
  name.textContent = side
    ? side.name + (side.you ? " · ты" : "")
    : (match.bye ? "Нет соперника" : "—");
  const mark = document.createElement("span");
  mark.className = "bracket-mark";
  // Пока пара не сыграна, в клетке стоит уровень и цвета нет: судить
  // до боя нечего, а знать, кто сильнее на бумаге, — полезно
  if (!side) {
    mark.textContent = match.bye ? "—" : "·";
    mark.title = match.bye ? "соперника нет" : "круга ещё не было";
  } else if (side.won) {
    mark.textContent = "✔";
    mark.title = "прошёл";
  } else if (side.out) {
    mark.textContent = "✘";
    mark.title = "вылетел";
  } else {
    mark.textContent = String(side.level);
    mark.title = side.level + " ур.";
  }
  line.append(name, mark);
  return line;
}

/** Записавшиеся, пока сетки ещё нет. */
function signedBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Записались · " + data.signed;
  box.appendChild(head);
  (data.players || []).forEach((one) => {
    const row = document.createElement("div");
    row.className = "bracket-side" + (one.you ? " you" : "");
    const name = document.createElement("span");
    name.className = "bracket-name";
    name.textContent = one.name + (one.you ? " · ты" : "");
    const mark = document.createElement("span");
    mark.className = "bracket-mark";
    mark.textContent = one.level + " ур.";
    row.append(name, mark);
    box.appendChild(row);
  });
  return box;
}

function nowSec() {
  return Math.floor(Date.now() / 1000);
}

function tickArena() {
  const node = document.querySelector("#arena .arena-clock");
  if (!node) return;
  const left = Math.max(0, Number(node.dataset.until || 0) - nowSec());
  node.textContent = fullClock(left);
  if (!left) loadArena();
}

// ---------- общежитие: комната студенту ----------
//
// Третье жильё города и первое бесплатное: комнату даёт учёба, а не
// кошелёк. Поэтому экран устроен вокруг одного вопроса — есть ли у тебя
// комната, — и всё остальное зависит от ответа.

let dormData = null;

async function openDorm() {
  showTab("dorm");
}

async function loadDorm() {
  try {
    const response = await fetch("api/dorm", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Общежитие не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderDorm(data);
  } catch (error) {
    el("dorm-note").textContent = error.message;
  }
}

async function dormAction(payload) {
  try {
    const data = await post("api/dorm", payload);
    haptic((feedback) => feedback.impactOccurred("light"));
    if (data.card) render(data.card, true);
    renderDorm(data);
  } catch (error) {
    popup("Общежитие", error.message);
    await loadDorm();
  }
}

function renderDorm(data) {
  dormData = data;
  el("dorm-note").textContent = data.said || data.note || "";
  el("shop-purse-dorm").textContent = "";
  el("shop-purse-dorm").appendChild(purse(data.credits || 0));

  const body = el("dorm-body");
  body.textContent = "";
  const room = data.room || {};
  if (!room.mine) {
    body.appendChild(dormOfferBox(data));
    return;
  }
  body.appendChild(dormRoomBox(data));
  if (room.closed) return;
  body.appendChild(dormVaultBox(data));
  body.appendChild(dormShelfBox(room));
}

/** Комнаты нет: кнопка для студента, записка для всех остальных. */
function dormOfferBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Комната в общежитии";
  box.appendChild(head);

  box.appendChild(
    paperRows([
      ["Плата", "бесплатно"],
      ["Срок", "пока учишься"],
      ["Мест под вещи", String(data.slots || 0)],
      ["Сейф", "в комнате"],
    ])
  );

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Получить комнату", {
      disabled: !data.can_take,
      hint: "Комнату дают студенту: сперва запишись на курс.",
      onClick: () => dormAction({ action: "room" }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Своя комната: номер, курс и — у запертой — выезд через администрацию. */
function dormRoomBox(data) {
  const room = data.room;
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = room.title.charAt(0).toUpperCase() + room.title.slice(1);
  if (room.closed) {
    const mark = document.createElement("span");
    mark.className = "shelf-count";
    mark.textContent = "заперта";
    head.appendChild(mark);
  }
  box.appendChild(head);

  box.appendChild(
    paperRows([
      ["Учёба", room.course_title],
      ["Выдана", room.given],
      [room.closed ? "Заперта" : "", room.closed ? room.closed_at : ""],
      ["Плата", "бесплатно"],
    ])
  );

  if (room.closed) {
    const note = document.createElement("p");
    note.className = "thing-note";
    note.textContent =
      "Администрация отдаёт всё разом: вещи в рюкзак, деньги из сейфа " +
      "наличными. После этого комнату можно получить снова — под новую учёбу.";
    box.appendChild(note);

    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Забрать у администрации", {
        onClick: () => dormAction({ action: "collect" }),
      })
    );
    box.appendChild(buttons);
  }
  return box;
}

/** Сейф комнаты: те же две кнопки, что у сейфа квартиры. */
function dormVaultBox(data) {
  const room = data.room;
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Сейф комнаты";
  box.appendChild(head);
  box.appendChild(vaultSum(room.vault));

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Деньги в сейфе лежат отдельно от наличных. Учёба кончится — их " +
    "отдадут вместе с вещами, у администрации.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Внести", {
      onClick: () =>
        openMoneySheet({
          title: "Внести в сейф",
          note:
            "Из того кошелька, которым ты платишь здесь: " +
            num(spendable(data)) + " 💰",
          max: spendable(data),
          hint: "Платить нечем.",
          onSum: (amount) => dormAction({ action: "deposit", amount: amount }),
        }),
    })
  );
  buttons.appendChild(
    button("Снять", {
      secondary: true,
      disabled: !room.vault,
      hint: "Сейф пуст.",
      onClick: () =>
        openMoneySheet({
          title: "Снять из сейфа",
          note: "В сейфе " + num(room.vault) + " 💰. Снятое ляжет наличными",
          max: room.vault,
          hint: "Сейф пуст.",
          onSum: (amount) => dormAction({ action: "cash", amount: amount }),
        }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Полки комнаты: четыре места, те же клетки, что в кладовой квартиры. */
function dormShelfBox(room) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Полки · " + room.items.length + " из " + room.slots;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Кладут и забирают здесь же. Учёба кончится — забытое будет ждать " +
    "у администрации, а не пропадёт.";
  box.appendChild(note);

  box.appendChild(
    shelfGrid({
      id: "dorm-grid",
      slots: room.slots,
      items: room.items,
      title: (one) => one.title + (one.when ? " · положено " + one.when : ""),
      onThing: (one) =>
        openThingSheet({
          thing: one,
          note: one.when ? "Лежит с " + one.when : "Лежит в комнате",
          onTake: (thing) => dormAction({ action: "take", item: thing.id }),
        }),
      onFree: () =>
        openPickSheet({
          bag: room.bag,
          free: room.free,
          note: "Свободных мест: " + room.free,
          onPick: (one) => dormAction({ action: "stash", item: one.id }),
        }),
    })
  );
  return box;
}

// ---------- машины: салон, гараж службы и свои ключи ----------
//
// Экран один на три дома. В салоне на полке цены — сутки, месяц и
// покупка; в гараже участка и парка — места и те, кто в разъезде.
// Разница в том, что приходит в `shelf`, а не в том, какой это экран.

let carsData = null;

async function openCars() {
  showTab("cars");
}

async function loadCars() {
  try {
    const response = await fetch("api/cars", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Машины не отвечают.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderCars(data);
  } catch (error) {
    el("cars-note").textContent = error.message;
  }
}

async function carsAction(payload, where) {
  try {
    const data = await post(where || "api/cars", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    renderCars(data);
    if (data.said) popup("Машины", data.said);
  } catch (error) {
    popup("Машины", error.message);
    await loadCars();
  }
}

/** То же, но ручкой рынка: там торгуют не с городом, а друг с другом. */
function carMarketAction(payload) {
  return carsAction(payload, "api/used-cars");
}

function renderCars(data) {
  carsData = data;
  el("cars-title").textContent = (data.garage ? "🅿️ " : "🚗 ") + data.title;
  el("cars-note").textContent = data.said || data.note || "";
  el("shop-purse-cars").textContent = "";
  el("shop-purse-cars").appendChild(purse(data.credits || 0));

  const body = el("cars-body");
  body.textContent = "";
  // Рынок вместо витрины: в этом доме торгуют друг с другом
  if (data.market) {
    body.appendChild(marketBox(data.market));
    return;
  }
  const list = document.createElement("div");
  list.className = "shelf-list";
  (data.shelf || []).forEach((one) => {
    list.appendChild(data.garage ? garageCar(one) : showcaseCar(one));
  });
  body.appendChild(list);
}

// ---------- авторынок: машины из рук в руки ----------
//
// Три полки, и у каждой своя кнопка: чужое покупают, своё снимают с
// продажи, своё из гаража выставляют. Цену ставит продавец, но в рамках
// салона — считает их сервер, страница только показывает.

function marketBox(market) {
  const box = document.createElement("div");

  box.appendChild(
    carMarketShelf(
      "🚗 В продаже",
      market.lots,
      "Пока никто ничего не выставил.",
      (one) => marketLot(one, true)
    )
  );
  if ((market.mine || []).length) {
    box.appendChild(
      carMarketShelf("🏷 Моё на продаже", market.mine, "", (one) =>
        marketLot(one, false)
      )
    );
  }
  if ((market.offer || []).length) {
    box.appendChild(
      carMarketShelf("🔑 Можно выставить", market.offer, "", offerCar)
    );
  }
  return box;
}

function carMarketShelf(title, rows, empty, make) {
  const shelf = document.createElement("section");
  shelf.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = title;
  const count = document.createElement("span");
  count.className = "shelf-count";
  count.textContent = String((rows || []).length);
  head.appendChild(count);
  shelf.appendChild(head);

  if (!(rows || []).length) {
    const none = document.createElement("p");
    none.className = "shelf-empty";
    none.textContent = empty;
    shelf.appendChild(none);
    return shelf;
  }
  const list = document.createElement("div");
  list.className = "shelf-list";
  rows.forEach((one) => list.appendChild(make(one)));
  shelf.appendChild(list);
  return shelf;
}

/** Лот: чужой покупают, свой снимают с продажи. */
function marketLot(one, theirs) {
  const box = carCard(one);
  box.appendChild(
    paperRows([
      ["Цена", num(one.price) + " 💰"],
      ["В салоне", num(one.salon) + " 💰"],
      [theirs ? "Продавец" : "Выставлена", theirs ? one.seller : one.listed],
    ])
  );
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    theirs
      ? button("Купить · " + num(one.price) + " 💰", {
          onClick: () => carMarketAction({ action: "buy", id: one.id }),
        })
      : button("Снять с продажи", {
          secondary: true,
          onClick: () => carMarketAction({ action: "withdraw", id: one.id }),
        })
  );
  box.appendChild(buttons);
  return box;
}

/** Своя машина из гаража: назвать цену и выставить. */
function offerCar(one) {
  const box = carCard(one);
  box.appendChild(
    paperRows([
      ["В салоне", num(one.salon) + " 💰"],
      ["Просить можно", one.hint],
    ])
  );
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Выставить на продажу", {
      onClick: () =>
        openMoneySheet({
          title: "Почём продаёшь?",
          note: one.title + ": " + one.hint,
          min: one.low,
          max: one.high,
          hint: "Цену держат в рамках салона.",
          onSum: (price) =>
            carMarketAction({ action: "sell", code: one.code, price: price }),
        }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Сама машина: картинка 16:9, скорость и подпись. */
function carPicture(car) {
  const box = document.createElement("div");
  box.className = "car-pic";
  if (!car.image) return box;
  const img = document.createElement("img");
  img.src = car.image;
  img.alt = car.title;
  img.addEventListener("error", () => {
    box.textContent = "🚗";
  });
  box.appendChild(img);
  return box;
}

function carHead(car) {
  const box = document.createElement("div");
  box.className = "car-head";
  const title = document.createElement("span");
  title.className = "car-title";
  title.textContent = car.title;
  const times = document.createElement("span");
  times.className = "car-times";
  // Скорость — главное и единственное свойство машины, и стоит она у
  // имени: по ней машины и выбирают
  times.textContent = "дорога " + car.times_text;
  box.append(title, times);
  return box;
}

function carCard(car) {
  const box = document.createElement("article");
  box.className = "car";
  box.append(carPicture(car), carHead(car));
  if (car.note) {
    const note = document.createElement("p");
    note.className = "thing-note";
    note.textContent = car.note;
    box.appendChild(note);
  }
  return box;
}

/** Условия одной машины отдельным листом.
 *
 * На витрине цены стоят и так, но лист — это и есть «карточка машины»,
 * про которую спрашивает бармен: по нему видно модель, три цены и
 * примечание, и открывается он нажатием, а не приездом экрана.
 */
function carDetails(one) {
  sawCard("cars", one.code);
  openSheet(one.title, one.note || "", true);
  const list = el("sheet-list");
  list.appendChild(carPicture(one));
  list.appendChild(
    paperRows([
      ["Сутки", num(one.day) + " 💰"],
      [
        "Месяц",
        num(one.month) + " 💰 · " + one.month_days + " суток по цене дня",
      ],
      ["Купить", num(one.price) + " 💰"],
    ])
  );
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Закрыть", { secondary: true, onClick: () => closeSheet() })
  );
  list.appendChild(buttons);
}

/** Машина на витрине салона: три цены и три кнопки. */
function showcaseCar(one) {
  const box = carCard(one);
  // Нажатие по машине открывает её условия отдельным листом. Кнопки
  // покупки ниже работают как работали: лист — не вместо них, а для
  // того, чтобы посмотреть, не нажимая
  const look = box.querySelector(".car-pic") || box;
  look.style.cursor = "pointer";
  look.addEventListener("click", () => carDetails(one));
  if (one.own) {
    const have = document.createElement("div");
    have.className = "thing-have";
    // Своя машина может стоять в гараже: без этой приписки «Твоя
    // насовсем» спорило бы с пустыми ключами в карточке
    have.textContent = one.parked_text
      ? "✓ Твоя насовсем · стоит: " + one.parked_text
      : "✓ Твоя насовсем";
    box.appendChild(have);
  } else if (one.rented) {
    const have = document.createElement("div");
    have.className = "thing-have";
    have.textContent = one.parked_text
      ? "Снята, осталось " + one.left_text + " · стоит: " + one.parked_text
      : "Снята, осталось " + one.left_text;
    box.appendChild(have);
  }
  box.appendChild(
    paperRows([
      ["Сутки", num(one.day) + " 💰"],
      ["Месяц", num(one.month) + " 💰 · " + one.month_days + " суток по цене дня"],
      ["Купить", num(one.price) + " 💰"],
    ])
  );
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  // Мест под машины нет — причина у кнопки одна на все три: не деньги,
  // а счёт машин, и говорить про деньги тут было бы неправдой
  const full = !one.fits;
  const why = full
    ? "Машин на руках столько, сколько держат. Поставь одну на парковку: "
      + "в особняке или у своей квартиры."
    : "";
  if (!one.own) {
    buttons.append(
      button("Сутки · " + num(one.day) + " 💰", {
        secondary: true,
        disabled: !one.can_rent_day,
        hint: why || "Не хватает денег на сутки.",
        onClick: () => carsAction({ action: "rent", code: one.code, span: "day" }),
      }),
      button("Месяц · " + num(one.month) + " 💰", {
        secondary: true,
        disabled: !one.can_rent_month,
        hint: why || "Не хватает денег на месяц.",
        onClick: () =>
          carsAction({ action: "rent", code: one.code, span: "month" }),
      }),
      button("Купить · " + num(one.price) + " 💰", {
        disabled: !one.can_buy,
        hint: why || "Не хватает денег на покупку.",
        onClick: () => carsAction({ action: "buy", code: one.code }),
      })
    );
  }
  if (one.rented) {
    buttons.appendChild(
      button("Сдать", {
        secondary: true,
        onClick: () => carsAction({ action: "give", code: one.code }),
      })
    );
  }
  if (buttons.childElementCount) box.appendChild(buttons);
  return box;
}

/** Машина в гараже службы: места, кто в разъезде и дадут ли тебе. */
function garageCar(one, act) {
  const press = act || carsAction;
  const box = carCard(one);
  const rows = [
    ["Мест в гараже", String(one.seats)],
    ["Свободно", String(one.free) + " из " + one.seats],
  ];
  if (one.price) rows.push(["За смену", num(one.price) + " 💰"]);
  if (one.holders.length) {
    rows.push([
      "В разъезде",
      one.holders.map((who) => (who.you ? "ты" : who.name)).join(", "),
    ]);
  }
  if (one.mine && one.left_text) rows.push(["У тебя до конца смены", one.left_text]);
  box.appendChild(paperRows(rows));

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (one.mine) {
    buttons.appendChild(
      button("Сдать в гараж", {
        onClick: () => press({ action: "give", code: one.code }),
      })
    );
  } else {
    buttons.appendChild(
      button(one.price ? "Взять · " + num(one.price) + " 💰" : "Взять", {
        disabled: !one.can_take,
        hint: one.why || "Сейчас эту машину не дадут.",
        onClick: () => press({ action: "take", code: one.code }),
      })
    );
  }
  box.appendChild(buttons);
  if (one.why && !one.mine) {
    const why = document.createElement("p");
    why.className = "thing-note muted";
    why.textContent = one.why;
    box.appendChild(why);
  }
  return box;
}

// ---------- ключи: за руль садятся в карточке ----------
//
// Машина не вещь: в рюкзаке её нет, и слота у неё нет. Ключи лежат под
// куклой — там же, где машину и видно: поверх образа, снизу.

let keysData = [];

async function loadKeys() {
  try {
    const response = await fetch("api/keys", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) return;
    const data = await response.json();
    renderKeys(data.keys || [], data.limit || 0);
  } catch (error) {
    // Молча: ключи — не повод для окна с ошибкой
  }
}

async function keysAction(payload) {
  try {
    const data = await post("api/keys", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    renderKeys(data.keys || [], data.limit || 0);
    if (data.said) popup("Машина", data.said);
  } catch (error) {
    popup("Машина", error.message);
    await loadKeys();
  }
}

// В ключах только то, что при бойце. Оставленная у здания машина
// отсюда уходит целиком: она стоит на улице, а не в кармане, — и
// видно её на карте, и забирают её оттуда же
function renderKeys(keys, limit) {
  keysData = keys;
  const box = el("bag-keys");
  const list = el("keys-list");
  if (!box || !list) return;
  box.classList.toggle("hidden", keys.length === 0);
  // Счёт со потолком: по нему видно, что машина у бойца не одна из
  // многих, а одна из отведённых — и сколько их отведено
  el("keys-count").textContent = keys.length
    ? String(keys.length) + (limit ? " из " + limit : "")
    : "";
  list.textContent = "";
  keys.forEach((one) => list.appendChild(keyCard(one)));
}

function keyCard(one) {
  const box = carCard(one);
  if (one.driving) box.classList.add("driving");
  const rows = [
    ["Дорога короче", "в " + one.times + " раз"],
    [one.own ? "Твоя" : "Осталось", one.own ? "насовсем" : one.left_text],
    // Заряд — второе число машины после скорости: от него зависит, доедет
    // она вообще или встанет на полпути
    ["Заряд", one.charge + "% · " + one.km_left + " км"],
  ];
  if (one.charging) {
    rows.push(["На колонке", one.charging_slot + "-я · АЗС"]);
  }
  box.appendChild(paperRows(rows));
  box.appendChild(chargeBar(one.charge));

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    one.driving
      ? button("Снять", {
          secondary: true,
          onClick: () => keysAction({ action: "park" }),
        })
      : button("За руль", {
          disabled: Boolean(one.empty || one.charging),
          hint: one.charging
            ? "Машина стоит на колонке АЗС. Сперва забери её оттуда."
            : "Заряд кончился — она не поедет. Заряжают на АЗС, у авторынка.",
          onClick: () => keysAction({ action: "wheel", code: one.code }),
        })
  );
  // Оставить машину можно у любого здания: она останется там и будет
  // видна каждому, кто туда придёт. Это не парковка — это улица, и из
  // ключей машина уходит совсем: забирают её с карты
  buttons.appendChild(
    button("Оставить машину", {
      secondary: true,
      disabled: Boolean(one.charging),
      hint: "Машина стоит на колонке АЗС. Сперва забери её оттуда.",
      onClick: () => askConfirm(
        "🚗 " + one.title,
        "Оставить её здесь? Из ключей она уйдёт: искать её на карте, "
        + "по значку 🚗 у дома. Увести её сможет кто угодно из мафии.",
      ).then((ok) => ok && keysAction({ action: "leave", code: one.code })),
    })
  );
  box.appendChild(buttons);
  return box;
}

// ---------- электростанция: «Чёрный пуск» ----------
//
// Рейд целиком живёт на сервере: страница только показывает снимок и
// шлёт кнопки. Ни шага, ни урона, ни победы она не считает — после
// обрыва связи достаточно спросить снимок заново, и человек
// продолжает с той же секунды.

let blackoutData = null;
let blackoutTimer = null;
let blackoutPoll = null;
let blackoutRate = 0;
let blackoutTarget = 0;

// Как часто спрашивать станцию. Шаг идёт десять секунд, и человек не
// должен выходить на карту, чтобы узнать, что он дошёл: пока экран
// открыт, правда приходит сама. В бою и в пути — чаще, в покое — реже
const STATION_POLL_LIVE = 2000;
const STATION_POLL_IDLE = 6000;

async function openBlackout() {
  showTab("blackout");
}

function watchStation() {
  if (blackoutPoll) return;
  armStationPoll(STATION_POLL_LIVE);
}

function armStationPoll(rate) {
  if (blackoutPoll && blackoutRate === rate) return;
  if (blackoutPoll) clearInterval(blackoutPoll);
  blackoutRate = rate;
  blackoutPoll = setInterval(loadBlackout, rate);
}

function stopWatchingStation() {
  if (blackoutPoll) clearInterval(blackoutPoll);
  blackoutPoll = null;
  blackoutRate = 0;
  if (blackoutTimer) clearInterval(blackoutTimer);
  blackoutTimer = null;
  // И шкалу перехода тоже: по её нулю экран сам идёт за новой
  // комнатой, а ушедшему с экрана станции этот запрос не нужен —
  // он заодно снова завёл бы опрос, который тут только что сняли
  if (blackoutWalkTimer) clearInterval(blackoutWalkTimer);
  blackoutWalkTimer = null;
  // Снимок, по которому нарисован экран, забываем: вернувшись, его
  // рисуют заново, а не достают из прошлого захода
  blackoutShot = "";
  blackoutViewShot = "";
  blackoutStage = null;
}

async function loadBlackout() {
  try {
    const response = await fetch("api/blackout", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Станция не отвечает.");
    renderBlackout(await response.json());
  } catch (error) {
    el("blackout-note").textContent = error.message;
  }
}

async function blackoutAction(payload) {
  try {
    const body = { ...payload, command: payload.command || stamp() };
    const data = await post("api/blackout", body);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.said) el("blackout-note").textContent = data.said;
    renderBlackout(data.state || data);
  } catch (error) {
    popup("Станция", error.message);
    await loadBlackout();
  }
}

// Номер команды: по нему сервер узнаёт повтор. Сеть теряет ответы, и
// человек жмёт ещё раз — второй раз делать ничего не нужно
function stamp() {
  return String(Date.now()) + ":" + Math.random().toString(36).slice(2, 8);
}

// Чем экран нарисован сейчас. Снимок приходит каждые две-шесть
// секунд, и почти всегда он тот же самый: отряд стоит, никто не
// ходит. Перерисовывать по нему экран заново — значит каждые пять
// секунд создавать заново и картинки, а трёхмегабайтная панорама на
// это отвечает морганием.
let blackoutShot = "";
let blackoutViewShot = "";
let blackoutStage = null;

function renderBlackout(data, force) {
  const body = el("blackout-body");
  const shot = JSON.stringify(data);
  if (!force && shot === blackoutShot && body.childElementCount) {
    blackoutData = data;
    armStationPoll(
      data && (data.walking || data.fight)
        ? STATION_POLL_LIVE : STATION_POLL_IDLE
    );
    return;
  }
  blackoutShot = shot;
  blackoutData = data;
  body.textContent = "";
  if (!data || !data.screen) return;
  // Темп опроса по тому, что происходит: в пути и в бою секунды
  // решают, в лобби и в покое — нет
  const hot = Boolean(data.walking || data.fight);
  armStationPoll(hot ? STATION_POLL_LIVE : STATION_POLL_IDLE);
  // Выбыл, а отряд идёт дальше: говорим один раз и не мешаем смотреть
  const said = data.farewell;
  if (said && !said.over) {
    const mark = data.run + ":" + said.kind;
    if (stationHeard !== mark) {
      stationHeard = mark;
      showStationEnd(said, null);
    }
  }
  if (data.screen === "over") return paintStationEnd(data, body);
  if (data.screen === "lobby") return paintBlackoutLobby(data, body);
  if (data.screen === "squad") return paintBlackoutSquad(data, body);
  paintBlackoutRun(data, body);
}

// ---------- чем станция кончилась ----------
//
// Прежде экран просто сменялся городским лобби: боец падал в бою и
// оказывался на карте, не узнав даже, что проиграл. Теперь поверх
// станции встаёт окно, и пока его не закрыли, в город не выставляем.
//
// Слова и кнопку называет сервер: исходов четыре, и выбирать их
// экрану не из чего — он не знает ни размера отряда, ни того, остался
// ли кто на ногах.

let stationHeard = "";  // какое прощание уже закрыли

function showStationEnd(said, onClose) {
  const veil = el("station-veil");
  el("station-said").textContent = said.words;
  const buttons = el("station-buttons");
  buttons.textContent = "";
  buttons.appendChild(
    button(said.button || "Продолжить", {
      onClick: () => {
        veil.classList.add("hidden");
        if (onClose) onClose();
      },
    })
  );
  veil.classList.remove("hidden");
}

/** Экран после конца: ничего, кроме окна. Закрыл — уходим в город. */
function paintStationEnd(data, body) {
  const said = data.farewell || {};
  showStationEnd(said, async () => {
    try {
      await post("api/blackout", { action: "heard" });
    } catch (error) {
      // Не услышали — не беда: окно встанет снова на следующем взгляде
    }
    loadBlackout();
  });
}

/** «2 дня 7 часов», «3 часа», «18 минут» — сколько ещё держится откат. */
function leftText(seconds) {
  const left = Math.max(0, Number(seconds) || 0);
  const days = Math.floor(left / 86400);
  const hours = Math.floor((left % 86400) / 3600);
  const minutes = Math.floor((left % 3600) / 60);
  const parts = [];
  if (days) parts.push(days + " " + plural(days, "день", "дня", "дней"));
  if (hours) parts.push(hours + " " + plural(hours, "час", "часа", "часов"));
  if (minutes && !days) {
    parts.push(minutes + " " + plural(minutes, "минуту", "минуты", "минут"));
  }
  return parts.join(" ") || "меньше минуты";
}

/** Город перед рейдом: окно входа и чужие отряды. */
function paintBlackoutLobby(data, body) {
  el("blackout-view").classList.add("hidden");
  el("blackout-clock").textContent = "";
  // Откат личный и важнее окна: станция открыта каждый вечер, а этому
  // бойцу — не каждый, и сказать это надо до кнопки, а не после отказа
  // Когда откроется — датой и часом, а не «через столько-то»: до
  // следующего вечера бывает двадцать с лишним часов. Строку считает
  // сервер: часы у него московские, а у телефона свои. Прежде сюда
  // приходил `clockText`, которому дают длительность, а дали метку
  // времени — и экран писал «29898240:00»
  el("blackout-note").textContent = data.locked_until
    ? data.locked_why + " " + leftText(data.locked_left) + "."
    : data.window
      ? "Окно входа открыто. Отряд от " + data.min + " до " + data.max + "."
      : "Окно закрыто. Следующее откроется — "
        + (data.opens_text || "скоро") + ".";

  if (data.overview) {
    const pic = document.createElement("img");
    pic.className = "blackout-overview";
    pic.src = data.overview;
    pic.alt = "Электростанция «Контур»";
    pic.loading = "lazy";
    pic.addEventListener("error", () => pic.remove());
    body.appendChild(pic);
  }

  // Кнопка горит только в окно: вне его сервер всё равно откажет, и
  // показывать живую кнопку значило бы звать на отказ
  const shut = Boolean(data.locked_until) || !data.window;
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button(
      data.locked_until ? "Станция закрыта" : "Начать миссию",
      {
        disabled: shut,
        hint: data.locked_until
          ? data.locked_why + " " + leftText(data.locked_left)
          : data.window
            ? "Награда за миссию — до " + (data.reward || 1000) + " 💰."
            : "Окно откроется " + (data.opens_text || "скоро") + ".",
        onClick: () => blackoutAction({ action: "open" }),
      }
    )
  );
  body.appendChild(buttons);
  if (!data.locked_until) {
    const said = document.createElement("p");
    said.className = "thing-note";
    // Правила станции — списком под кнопкой: четыре строки, и каждая
    // отвечает на вопрос, который задают до входа, а не после
    [
      "Миссия доступна каждый день с " + (data.window_from || "19:00")
        + " до " + (data.window_to || "23:00") + ".",
      "На прохождение даётся " + (data.limit_hours || 3) + " "
        + plural(data.limit_hours || 3, "час", "часа", "часов")
        + ". Отряд до " + (data.max || 5) + " человек.",
      "При гибели следующий раз можно попробовать через "
        + (data.died_hours || 3) + " "
        + plural(data.died_hours || 3, "час", "часа", "часов") + ".",
      "При прохождении миссии полностью следующий раз можно пройти через "
        + (data.won_days || 3) + " "
        + plural(data.won_days || 3, "сутки", "суток", "суток") + ".",
    ].forEach((line, at) => {
      if (at) said.appendChild(document.createElement("br"));
      said.appendChild(document.createTextNode(line));
    });
    body.appendChild(said);
  }

  (data.squads || []).forEach((one) => {
    const row = document.createElement("article");
    row.className = "case";
    const head = document.createElement("header");
    head.className = "case-head";
    const who = document.createElement("span");
    who.className = "case-who";
    who.textContent = "Отряд " + one.leader;
    const sum = document.createElement("span");
    sum.className = "case-sum";
    sum.textContent = one.size + " из " + one.max;
    head.append(who, sum);
    row.appendChild(head);
    const names = document.createElement("p");
    names.className = "case-note";
    names.textContent = (one.names || []).join(", ");
    row.appendChild(names);
    if (one.can_join) {
      const act = document.createElement("div");
      act.className = "thing-buttons";
      act.appendChild(
        button("Встать в отряд", {
          onClick: () => blackoutAction({ action: "join", run: one.run }),
        })
      );
      row.appendChild(act);
    }
    body.appendChild(row);
  });

  if ((data.paid || []).length) {
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = "За этот цикл уже получено: "
      + data.paid.map((one) => one.stage + " · " + one.amount + " 💰").join(", ");
    body.appendChild(said);
  }
}

/** Отряд собран, станция ждёт. */
function paintBlackoutSquad(data, body) {
  el("blackout-view").classList.add("hidden");
  el("blackout-clock").textContent = "";
  el("blackout-note").textContent =
    "Отряд: " + data.squad.length + ". Выводит лидер, от " + data.min + ".";
  body.appendChild(blackoutSquadBox(data.squad));

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (data.can_start) {
    buttons.appendChild(
      button("На станцию", {
        onClick: () => blackoutAction({ action: "start" }),
      })
    );
  }
  buttons.appendChild(
    button("Выйти из отряда", {
      secondary: true,
      hint: "Пока отряд в городе. Со станции уйти уже нельзя.",
      onClick: () => blackoutAction({ action: "leave" }),
    })
  );
  body.appendChild(buttons);
}

function blackoutSquadBox(squad) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "👥 Отряд";
  box.appendChild(head);
  (squad || []).forEach((one) => {
    const row = document.createElement("div");
    row.className = "bracket-side" + (one.me ? " mine" : "");
    const name = document.createElement("span");
    name.className = "bracket-name";
    name.textContent = (one.leader ? "★ " : "") + one.name
      + (one.bot ? " · союзник" : "")
      + (one.max ? " · " + one.hp + "/" + one.max : "");
    row.appendChild(name);
    if (one.down) {
      const tag = document.createElement("span");
      tag.className = "bracket-score";
      tag.textContent = "лежит";
      row.appendChild(tag);
    }
    box.appendChild(row);
  });
  return box;
}

/** Рейд идёт: комната, отряд, цель и кнопки. */
function paintBlackoutRun(data, body) {
  // Панорама ушла в саму сцену: там она фон, по которому нарисованы
  // стены и проёмы, а отдельной картинкой сверху она только отнимала
  // высоту у того, ради чего её показывают
  el("blackout-view").classList.add("hidden");
  el("blackout-title").textContent = "⚡ " + (data.room.name || "Станция");
  el("blackout-note").textContent = data.goal || "";
  paintBlackoutClock(data);

  // Сцена и шкала перехода стоят всегда: комнату с её зомби видно и в
  // бою, а шкала — то место, где вообще что-либо происходит
  if (data.view) body.appendChild(blackoutStageKeep(data));
  body.appendChild(blackoutWalkBar(data));

  // Бой забирает экран целиком: ниже шкалы остаётся только он, как в
  // любом другом рейде. Джойстик, карта и склянки под боем — это
  // приглашение нажать не то
  if (data.fight) {
    body.appendChild(blackoutFightBox(data));
    return;
  }
  // Бой кончился, но управление ещё не вернулось: сперва итог и
  // кнопка под ним. Иначе последний размен сметало с экрана прежде,
  // чем его успевали прочитать
  if (data.aftermath) {
    body.appendChild(blackoutFinish(data));
    return;
  }

  // Под шкалой — то, что делают руками здесь и сейчас: взять, сдать,
  // нажать на пульте, эвакуироваться
  const acts = blackoutActionsBox(data);
  if (acts) body.appendChild(acts);
  // Джойстик с гнёздами модулей рядом, под ними схема этажа: один
  // блок управления, и разрывать его списками незачем
  body.appendChild(blackoutStickRow(data));
  if (data.map) body.appendChild(blackoutMapBox(data.map));
  const potions = blackoutPotionBox(data);
  if (potions) body.appendChild(potions);
  // Отряд в самом низу: по нему сверяются, а не ходят
  body.appendChild(blackoutSquadBox(data.squad));
}

/** Сцена, но та же самая, пока вид не изменился.
 *
 * Снимок приходит чаще, чем меняется комната, и на каждый из них
 * строить сцену заново незачем: браузер выбрасывает загруженную
 * картинку вместе со старым узлом и берётся за неё опять — отсюда и
 * моргание раз в несколько секунд. Узел переживает перерисовку: пока
 * боец стоит и смотрит в ту же сторону, на экран возвращается он же.
 */
function blackoutStageKeep(data) {
  const shot = JSON.stringify(data.view);
  if (shot === blackoutViewShot && blackoutStage) return blackoutStage;
  blackoutViewShot = shot;
  blackoutStage = blackoutStageBox(data);
  return blackoutStage;
}

/** Джойстик, под ним — модули в ряд.
 *
 * Модули стоят у самого джойстика не для красоты: по ним смотрят
 * ровно тогда, когда решают, куда идти дальше, — а идут отсюда же.
 * Рядом, сбоку, они отнимали у пада ширину, и на узком телефоне
 * клавиши жались; под ним — своя строка во всю ширину.
 */
function blackoutStickRow(data) {
  const row = document.createElement("div");
  row.className = "stick-row";
  row.appendChild(blackoutStickBox(data));
  row.appendChild(blackoutItemsBox(data));
  return row;
}

/** Итог боя и кнопка, которой возвращают управление. */
function blackoutFinish(data) {
  const box = document.createElement("div");
  box.className = "fight-finish";
  (data.aftermath.lines || []).forEach((said) => {
    if (!said) return;
    const line = document.createElement("p");
    line.className = "log-line";
    line.textContent = said;
    box.appendChild(line);
  });
  const close = document.createElement("button");
  close.type = "button";
  close.className = "btn neon wide";
  close.textContent = "Завершить бой";
  close.addEventListener("click", () => blackoutAction({ action: "done" }));
  box.appendChild(close);
  return box;
}

function paintBlackoutClock(data) {
  const chip = el("blackout-clock");
  if (blackoutTimer) clearInterval(blackoutTimer);
  const ends = data.ends_at || 0;
  const paint = () => {
    const left = Math.max(0, ends - Math.floor(Date.now() / 1000));
    chip.textContent = ends ? "⏱ " + clockLeft(left) : "";
    chip.classList.toggle("hot", left > 0 && left <= 15 * 60);
  };
  paint();
  if (ends) blackoutTimer = setInterval(paint, 1000);
}

function clockLeft(seconds) {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m + ":" + String(s).padStart(2, "0");
}

/** Три модуля запуска — картинками: серая не найдена, цветная найдена.
 *
 * Названия с формой гнезда тут стояли, пока картинок не было. Теперь
 * есть, и цвет говорит то же самое быстрее любой подписи: названия
 * ушли в подсказку, а рядом с джойстиком встало то, что видно боковым
 * зрением. Картинки нет — остаётся форма гнезда, как раньше.
 */
function blackoutItemsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🔺 Элементы запуска";
  box.appendChild(head);
  const row = document.createElement("div");
  row.className = "blackout-items";
  (data.items || []).forEach((one) => {
    const cell = document.createElement("div");
    cell.className = "blackout-item" + (one.have ? " have" : "");
    cell.title = one.title
      + (one.installed ? " — в гнезде" : one.have ? " — у отряда" : " — не найден");
    if (one.image) {
      const pic = document.createElement("img");
      pic.className = "blackout-item-pic";
      pic.src = one.image;
      pic.alt = one.title;
      pic.addEventListener("error", () => {
        pic.remove();
        cell.appendChild(blackoutItemShape(one));
      });
      cell.appendChild(pic);
    } else {
      cell.appendChild(blackoutItemShape(one));
    }
    if (one.installed) {
      const tag = document.createElement("span");
      tag.className = "blackout-item-tag";
      tag.textContent = "в гнезде";
      cell.appendChild(tag);
    }
    row.appendChild(cell);
  });
  box.appendChild(row);
  return box;
}

/** Форма гнезда вместо картинки: когда картинки нет или она не дошла. */
function blackoutItemShape(one) {
  const mark = document.createElement("span");
  mark.className = "blackout-shape";
  mark.textContent = one.shape;
  return mark;
}

/** Что делают в этой комнате руками: взять, сдать, нажать, уйти.
 *
 * Списка дверей тут больше нет, и это не упрощение: куда можно пойти,
 * видно на сцене и на схеме этажа, а ходят джойстиком. Строка «на
 * север — O03» рядом с ними была третьим ответом на тот же вопрос.
 *
 * Пусто — значит, в комнате делать нечего, и полку с одним заголовком
 * не ставим.
 */
function blackoutActionsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🎯 Здесь";
  box.appendChild(head);
  if (data.walking) return null;

  if (data.locked) {
    const why = document.createElement("p");
    why.className = "thing-note";
    why.textContent = data.locked;
    box.appendChild(why);
  }

  if (data.task) box.appendChild(blackoutTaskRow(data.task));
  if (data.pickup && data.pickup.can_take) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Взять: " + data.pickup.title, {
        onClick: () => blackoutAction({ action: "take" }),
      })
    );
    box.appendChild(buttons);
  }
  if (data.console) box.appendChild(blackoutConsoleRow(data));
  if (data.can_extract) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Эвакуироваться", {
        onClick: () => blackoutAction({ action: "extract" }),
      })
    );
    box.appendChild(buttons);
  }

  return box.children.length > 1 ? box : null;
}

function blackoutTaskRow(task) {
  const row = document.createElement("article");
  row.className = "case";
  const head = document.createElement("header");
  head.className = "case-head";
  const who = document.createElement("span");
  who.className = "case-who";
  who.textContent = task.title;
  head.appendChild(who);
  row.appendChild(head);
  const hint = document.createElement("p");
  hint.className = "case-note";
  hint.textContent = task.done ? "Сделано." : task.why || task.hint;
  row.appendChild(hint);
  if (task.can_do) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button(task.title, {
        onClick: () => blackoutAction({ action: "task" }),
      })
    );
    row.appendChild(buttons);
  }
  return row;
}

/** Рубка: три гнезда, готовность и синхронизация. */
function blackoutConsoleRow(data) {
  const box = document.createElement("article");
  box.className = "case";
  const head = document.createElement("header");
  head.className = "case-head";
  const who = document.createElement("span");
  who.className = "case-who";
  who.textContent = "Пульт перезапуска";
  const sum = document.createElement("span");
  sum.className = "case-sum";
  sum.textContent = data.console.restarted
    ? "станция запущена"
    : "волна " + data.console.wave + " из " + data.console.waves;
  head.append(who, sum);
  box.appendChild(head);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  (data.console.slots || []).forEach((slot) => {
    if (slot.filled || !slot.have) return;
    buttons.appendChild(
      button(slot.mark + " " + slot.shape, {
        onClick: () => blackoutAction({ action: "install", item: slot.code }),
      })
    );
  });
  if (!data.console.restarted) {
    if (data.console.can_sync) {
      buttons.appendChild(
        button("Синхронизировать сеть", {
          onClick: () => blackoutAction({ action: "sync" }),
        })
      );
    } else if (data.console.wave === 0) {
      buttons.appendChild(
        button("Готов к обороне", {
          onClick: () => blackoutAction({ action: "confirm" }),
        })
      );
    }
  }
  if (buttons.children.length) box.appendChild(buttons);
  return box;
}

/** Бой: кто против кого, телеграф и выбор хода. */
function blackoutFightBox(data) {
  const fight = data.fight;
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = fight.kind === "defense"
    ? "🛡 Оборона · волна " + fight.wave + " из " + fight.waves
    : "⚔️ Бой · ход " + fight.turn;
  box.appendChild(head);

  if (fight.telegraph && fight.telegraph.title) {
    const warn = document.createElement("p");
    warn.className = "blackout-telegraph";
    warn.textContent = "⚠️ " + fight.telegraph.title + ". "
      + (fight.telegraph.hint || "");
    box.appendChild(warn);
  }
  if (fight.shield) {
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = "Щит держит: половина урона уходит впустую.";
    box.appendChild(said);
  }
  if (fight.window) {
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = "Окно уязвимости: " + fight.window + " ход(а).";
    box.appendChild(said);
  }

  box.appendChild(blackoutBoard(data));
  // Приёмы — та же панель, что на ринге и в рейде, и стоит она там же:
  // над выбором хода. Шкала энергии тут своя на бой
  const tricks = abilityPanel(fight.abilities, (trick) =>
    blackoutAction({ action: "ability", code: trick.code })
  );
  if (tricks) box.appendChild(tricks);
  box.appendChild(blackoutTurnBox(data));
  if ((fight.waiting || []).length) {
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = "Ждём: " + fight.waiting.join(", ");
    box.appendChild(said);
  }
  // Ход боя — словами судьи и в том же виде, что на ринге и в рейде:
  // свежее сверху, урон выделен. Сервер уже прислал ленту свежим
  // вперёд, переворачивать её тут нечего
  const log = fight.log || [];
  if (log.length) {
    const lane = document.createElement("div");
    lane.className = "fight-log";
    const head = document.createElement("h2");
    head.className = "shelf-head";
    head.textContent = "Ход боя";
    lane.appendChild(head);
    log.forEach((line) => lane.appendChild(judgeLine(line)));
    box.appendChild(lane);
  }
  return box;
}

/** Доска станции: отряд против зомби, как в любом другом рейде.
 *
 * Частями она собрана теми же, что доска банды и казино: колода
 * союзников, скрещённые клинки, колода соперников. Разной боёвки в
 * игре быть не должно — боец, умеющий драться в рейде, умеет драться
 * и здесь, и переучиваться ему незачем.
 *
 * Одно отличие от банды есть, и оно станционное: цель выбирают сами.
 * Поэтому карта в колоде соперников нажимается — нажал, и зомби
 * переехал наверх крупной картой.
 */
function blackoutBoard(data) {
  const fight = data.fight;
  const box = document.createElement("div");
  box.className = "raid-board station";

  const party = (fight.party || []).map(blackoutMateShape);
  const you = party.find((one) => one.you) || null;
  const mates = party.filter((one) => !one.you);
  box.appendChild(
    deckOf("raid-mates", mateCards(mates), you ? blackoutYouCard(you) : null)
  );

  const swords = document.createElement("p");
  swords.className = "versus";
  swords.textContent = "⚔️";
  box.appendChild(swords);

  const foes = (fight.foes || []).map(blackoutFoeShape);
  const target = foes.find((one) => one.id === blackoutTarget) || foes[0]
    || null;
  // Колоду сортируем сами, той же сортировкой, и по ней же развешиваем
  // нажатия: `foeCards` отдаёт карты в порядке, в каком их получил
  const rest = byTheLiving(
    foes.filter((one) => !target || one.id !== target.id)
  );
  const cards = foeCards(rest);
  cards.forEach((card, at) => {
    const foe = rest[at];
    card.classList.add("stack-pick");
    card.addEventListener("click", () => {
      blackoutTarget = foe.id;
      renderBlackout(blackoutData, true);
    });
  });
  const big = target ? bossCard(target, true) : null;
  if (big && target) {
    // Крупная карта — уже цель, второй раз её выбирать незачем. Зато по
    // ней открывается, с кем боец имеет дело: чем бьёт, что на нём
    // надето и сколько у него чего
    big.classList.add("stack-pick");
    big.addEventListener("click", () => blackoutFoeSheet(target.kind));
  }
  box.appendChild(deckOf("raid-foes", cards, big));
  return box;
}

/** Карточка зомби: кто он, чем силён и что на нём надето. */
function blackoutFoeSheet(kind) {
  const cards = ((blackoutData || {}).fight || {}).cards || {};
  const card = cards[kind];
  if (!card) return;
  openSheet(card.title + " [" + card.level + "]", card.about || "");
  const list = el("sheet-list");

  if (card.image) {
    const pic = document.createElement("img");
    pic.className = "foe-face";
    pic.src = card.image;
    pic.alt = card.title;
    pic.addEventListener("error", () => pic.remove());
    list.appendChild(pic);
  }

  const head = document.createElement("p");
  head.className = "thing-note";
  head.textContent = card.class_title
    + (card.weapon ? " · бьёт " + card.weapon : "");
  list.appendChild(head);

  list.appendChild(paperRows(
    (card.stats || []).map(([title, value]) => [title, String(value)])
  ));
  list.appendChild(paperRows(card.numbers || []));

  const gear = card.gear || [];
  if (!gear.length) return;
  const shelf = document.createElement("h2");
  shelf.className = "shelf-head";
  shelf.textContent = "🎒 Экипировка";
  list.appendChild(shelf);
  const row = document.createElement("div");
  row.className = "foe-gear";
  gear.forEach((one) => {
    const cell = document.createElement("button");
    cell.type = "button";
    cell.className = "foe-slot";
    cell.title = one.title;
    if (one.image) {
      const pic = document.createElement("img");
      pic.src = one.image;
      pic.alt = one.title;
      pic.loading = "lazy";
      // Снимка может не быть — тогда остаётся подпись: пустая рамка
      // читалась бы как «слот пустой», а он занят
      pic.addEventListener("error", () => pic.remove());
      cell.appendChild(pic);
    }
    const name = document.createElement("span");
    name.className = "foe-slot-name";
    name.textContent = one.title;
    cell.appendChild(name);
    // Нажал на вещь — развернулось, что она даёт. Так же, как в
    // инвентаре бойца: числа лежат под вещью, а не рядом с ней
    cell.addEventListener("click", () => blackoutGearSheet(card, one));
    row.appendChild(cell);
  });
  list.appendChild(row);
}

/** Что даёт вещь зомби. Открывается поверх его карточки. */
function blackoutGearSheet(card, gear) {
  openSheet(gear.title, gear.slot_title + " · " + card.title);
  const list = el("sheet-list");
  if (gear.image) {
    const pic = document.createElement("img");
    pic.className = "foe-face";
    pic.src = gear.image;
    pic.alt = gear.title;
    pic.addEventListener("error", () => pic.remove());
    list.appendChild(pic);
  }
  const rows = (gear.bonuses || []).map((one) => [
    one.title, one.text || String(one.value ?? ""),
  ]);
  if (rows.length) list.appendChild(paperRows(rows));
  const back = document.createElement("div");
  back.className = "thing-buttons";
  back.appendChild(
    button("К бойцу", { onClick: () => blackoutFoeSheet(card.kind) })
  );
  list.appendChild(back);
}

/** Боец станции в том виде, в каком боёвка рисует любого союзника. */
function blackoutMateShape(one) {
  return {
    user_id: one.id,
    you: Boolean(one.me),
    alive: Boolean(one.alive),
    acted: Boolean(one.acted),
    emoji: one.emoji,
    name: one.name,
    level: one.level,
    hp: one.hp,
    max_hp: one.max,
    percent: one.percent,
  };
}

/** Зомби в том же виде, в каком боёвка рисует любого соперника.
 *
 * Павших сервер в снимок не кладёт вовсе, поэтому `alive` тут всегда
 * верно: в колоде стоят только те, кто ещё держится.
 */
function blackoutFoeShape(foe) {
  return {
    id: foe.id,
    number: foe.id,
    kind: foe.kind || "fighter",
    alive: true,
    image: foe.art || "",
    emoji: foe.boss ? "☠️" : "🧟",
    title: foe.name,
    level: foe.level || 0,
    hp: foe.hp,
    max_hp: foe.max,
    percent: foe.percent,
  };
}

/** Своя карточка: крупная, как у соперника, но без счёта урона.
 *
 * В рейде на этой строке стоит «урона N» — по нему делят вещь с
 * банды. Станция добычу так не делит и урона по бойцам не считает,
 * поэтому писать «урона 0» было бы неправдой, а не мелочью.
 */
function blackoutYouCard(one) {
  const box = document.createElement("div");
  box.className = "raid-you" + (one.alive ? "" : " down");
  const name = document.createElement("p");
  name.className = "fight-name";
  name.textContent = mateMark(one) + one.emoji + " " + one.name
    + " [" + one.level + "] — ты";
  const hp = document.createElement("p");
  hp.className = "fight-hp";
  hp.textContent = one.alive ? one.hp + "/" + one.max_hp : "💀 выбыл";
  box.append(name, hp);
  if (one.alive) box.appendChild(fightBar(one));
  return box;
}

// Намеченный ход: он живёт на странице до нажатия, и экран, который
// сам себя перерисовывает каждые две секунды, его не сбивает —
// переключатели отмечаются по нему заново
let blackoutDraft = { attacks: {}, block: null };

function blackoutHands(fight) {
  return (fight && fight.hands) || [
    { hand: 0, icon: "👊", title: "Кулаки", label: "Удар" },
  ];
}

function blackoutReady(hands) {
  return Boolean(blackoutDraft.block)
    && hands.every((row) => blackoutDraft.attacks[row.hand]);
}

function paintBlackoutDraft() {
  document.querySelectorAll("#blackout-body .zone").forEach((label) => {
    const dot = label.querySelector("input");
    label.classList.toggle("on", Boolean(dot && dot.checked));
  });
  const go = el("blackout-go");
  if (go) {
    const fight = (blackoutData || {}).fight || {};
    go.disabled = Boolean(fight.acted) || !blackoutReady(blackoutHands(fight));
  }
}

/** Выбор хода — тот же, что в клубе, в рейде и на стадионе.
 *
 * Станция когда-то рисовала свой ряд мелких кнопок в строку: пять зон
 * удара, под ними пять зон блока. На телефоне в эту строку они
 * помещались только мелкими, а главное — боец, который ходит в рейды,
 * здесь видел другой орган управления и должен был переучиваться.
 * Теперь тут `zoneColumns`: столбец на каждую руку с оружием и столбец
 * блока своей ширины.
 *
 * Со второй рукой это ещё и честнее: раньше экран слал одну зону на
 * оба удара, и вторая рука била туда же, куда первая, — выбрать ей
 * цель было нечем.
 */
function blackoutTurnBox(data) {
  const fight = data.fight;
  const box = document.createElement("div");
  box.className = "turn-form";
  const hands = blackoutHands(fight);

  box.appendChild(zoneColumns(
    hands, fight.attacks || [], fight.blocks || [],
    () => blackoutDraft, "blackout", paintBlackoutDraft
  ));

  const go = document.createElement("button");
  go.type = "button";
  go.id = "blackout-go";
  go.className = "btn neon wide";
  go.textContent = fight.acted ? "Ждём остальных" : "Вперёд!";
  go.disabled = Boolean(fight.acted) || !blackoutReady(hands);
  go.addEventListener("click", () => {
    const move = {
      action: "fight",
      // Зоны уходят по рукам по порядку: служба раздаёт их ударам, а
      // блок разводит на свою ширину сама
      attacks: hands.map((row) => blackoutDraft.attacks[row.hand]),
      block: [blackoutDraft.block],
      target: blackoutTarget,
    };
    blackoutDraft = { attacks: {}, block: null };
    blackoutAction(move);
  });
  box.appendChild(go);

  if (fight.arena) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button(fight.arena.title, {
        secondary: true,
        hint: fight.arena.hint,
        disabled: Boolean(fight.acted),
        onClick: () => blackoutAction({
          action: "fight", arena: fight.arena.code,
        }),
      })
    );
    box.appendChild(buttons);
  }
  return box;
}

/** Склянки из рюкзака: то, чем лечатся, когда ждать десять минут некогда.
 *
 * Передышки за зачищенную комнату станция не даёт: из боя боец выходит
 * с тем, что осталось. Дальше либо стоять и ждать, либо пить.
 */
function blackoutPotionBox(data) {
  const rows = (data.potions || []).filter((one) => one.count > 0);
  if (!rows.length) return null;
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🧪 Склянки";
  box.appendChild(head);

  const me = (data.squad || []).find((one) => one.me) || {};
  const hurt = Number(me.percent || 0) < 100;
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  rows.forEach((one) => {
    buttons.appendChild(
      button(one.emoji + " " + one.title + " ×" + one.count, {
        secondary: !hurt,
        disabled: !one.can_drink,
        hint: one.full
          ? "Доливает до полного."
          : "Доливает " + one.heal + " ❤️.",
        onClick: () => blackoutAction({ action: "drink", code: one.code }),
      })
    );
  });
  box.appendChild(buttons);

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = hurt
    ? "Можно и просто постоять: раны затягиваются сами, десять минут до полного."
    : "Пока целы — склянки побереги.";
  box.appendChild(said);
  return box;
}

// Лидер по умолчанию уводит отряд разом, но может пойти и один:
// в подземелье это обычное дело — разойтись по комнатам и собраться
// у двери. Остальные всегда ходят сами за себя: команда «вести»
// принадлежит лидеру, и сервер её так и проверяет
let blackoutAlone = false;

/** Каким ходом двигается этот игрок: своим или за весь отряд. */
function blackoutMoveKind(data) {
  const leads = data && data.leader && data.me && data.leader === data.me;
  return leads && !blackoutAlone ? "lead" : "go";
}

function blackoutWalk(data, room) {
  return blackoutAction({ action: blackoutMoveKind(data), room: room });
}

/** Вид от первого лица: коридор в перспективе, зомби и то, что лежит.
 *
 * Панорам в материалах восемь на шестьдесят четыре комнаты — по одной
 * на зону, — поэтому фотография тут фон настроения, а не вид
 * конкретной стены. Сама комната рисуется геометрией: пол, потолок,
 * три стены и проёмы там, где из неё есть ходы. Куда боец повёрнут,
 * знает сервер; сюда приходит уже разложенное на «впереди, слева,
 * справа, позади».
 *
 * Одноточечная перспектива: дальняя стена — прямоугольник в середине,
 * боковые — трапеции от края экрана к его углам. Этого хватает, чтобы
 * коридор читался коридором, а проём — проёмом.
 */
const STAGE_W = 640;
const STAGE_H = 360;
// Дальняя стена: прямоугольник в середине кадра. От его края идут
// трапеции боковых стен, пола и потолка — всё по этим четырём числам
const FAR = { x: 170, y: 86, w: 300, h: 188 };

function blackoutStageBox(data) {
  const view = data.view;
  const box = document.createElement("section");
  box.className = "stage";
  if (!view) return box;

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 " + STAGE_W + " " + STAGE_H);
  svg.setAttribute("class", "stage-canvas");

  // Фон: сперва общий вид зоны — он есть у каждой комнаты и виден в
  // проёме дальней стены и сквозь полумрак
  const back = (href, cls) => {
    const pic = document.createElementNS("http://www.w3.org/2000/svg", "image");
    pic.setAttributeNS("http://www.w3.org/1999/xlink", "href", href);
    pic.setAttribute("x", 0);
    pic.setAttribute("y", 0);
    pic.setAttribute("width", STAGE_W);
    pic.setAttribute("height", STAGE_H);
    pic.setAttribute("preserveAspectRatio", "xMidYMid slice");
    pic.setAttribute("class", cls);
    return pic;
  };
  if (view.panorama) svg.appendChild(back(view.panorama, "stage-back"));

  // Нарисованная комната лежит отдельной группой: у комнаты, которой
  // панораму уже отрисовали, она уходит целиком. Своей фотографии на
  // каждую сторону стоит больше любой геометрии, и поверх неё рисовать
  // нечего — зомби и ящик встанут на саму фотографию
  const shell = document.createElementNS("http://www.w3.org/2000/svg", "g");
  shell.setAttribute("class", "stage-shell");
  svg.appendChild(shell);

  const poly = (points, cls) => {
    const node = document.createElementNS(
      "http://www.w3.org/2000/svg", "polygon"
    );
    node.setAttribute("points", points.map((p) => p.join(",")).join(" "));
    node.setAttribute("class", cls);
    return node;
  };
  const R = FAR.x + FAR.w;
  const B = FAR.y + FAR.h;
  // Пол и потолок — трапеции от края кадра к краю дальней стены
  shell.appendChild(poly(
    [[0, STAGE_H], [STAGE_W, STAGE_H], [R, B], [FAR.x, B]], "stage-floor"
  ));
  shell.appendChild(poly(
    [[0, 0], [STAGE_W, 0], [R, FAR.y], [FAR.x, FAR.y]], "stage-ceiling"
  ));

  // Боковые стены и дальняя: в каждой либо проём, либо кладка
  const walls = [
    ["left", [[0, 0], [FAR.x, FAR.y], [FAR.x, B], [0, STAGE_H]],
      [FAR.x - 64, FAR.y + 22, 58, FAR.h - 44]],
    ["right", [[STAGE_W, 0], [R, FAR.y], [R, B], [STAGE_W, STAGE_H]],
      [R + 6, FAR.y + 22, 58, FAR.h - 44]],
    ["ahead", [[FAR.x, FAR.y], [R, FAR.y], [R, B], [FAR.x, B]],
      [FAR.x + FAR.w / 2 - 48, FAR.y + 54, 96, FAR.h - 54]],
  ];
  walls.forEach(([where, shape, hole]) => {
    const side = (view.sides || {})[where] || { wall: true };
    shell.appendChild(poly(shape, "stage-wall stage-wall-" + where));
    if (side.wall) return;
    // Проём рисуется, но не нажимается. Ходят джойстиком, и двух
    // способов сделать шаг на экране быть не должно: нажатая стена
    // уводила отряд не туда, куда боец собирался, чаще, чем помогала
    const door = document.createElementNS(
      "http://www.w3.org/2000/svg", "rect"
    );
    door.setAttribute("x", hole[0]);
    door.setAttribute("y", hole[1]);
    door.setAttribute("width", hole[2]);
    door.setAttribute("height", hole[3]);
    door.setAttribute("rx", 4);
    door.setAttribute(
      "class",
      "stage-door"
      + (side.can_go ? "" : " shut")
      + (side.danger ? " danger" : "")
      + (side.goal ? " goal" : "")
      + (side.seen ? "" : " fog")
    );
    const hint = document.createElementNS(
      "http://www.w3.org/2000/svg", "title"
    );
    hint.textContent = side.name
      + (side.can_go ? "" : " — " + (side.why || "закрыто"));
    door.appendChild(hint);
    shell.appendChild(door);
  });

  // А если у комнаты есть свои кадры в эту сторону — они ложатся
  // поверх нарисованной и снимают её совсем. Кадров несколько, и это
  // не запас прочности: отрисовка идёт пачками, и сохраняют их то
  // `.jpg`, то `.png`. Пробуем по очереди; не нашлось ни одного (а
  // нарисовали пока не всем комнатам) — комната останется
  // нарисованной. Отдельного списка готовых комнат никто не ведёт,
  // его заменяет сам бакет
  const eyes = (view.eyes || []).filter(Boolean);
  if (eyes.length) {
    const tryOne = (at) => {
      if (at >= eyes.length) return;
      const eye = back(eyes[at], "stage-eye");
      // Кадры иных комнат нарисованы зеркально: лево с правом
      // поменяны местами. Отражаем саму картинку — переставить стены
      // тут нечем, зеркало не поворот
      if (view.eyes_flip) {
        eye.setAttribute("transform", "translate(" + STAGE_W + ",0) scale(-1,1)");
      }
      eye.addEventListener("load", () => {
        shell.remove();
        box.classList.add("photo");
      });
      eye.addEventListener("error", () => {
        eye.remove();
        tryOne(at + 1);
      });
      svg.appendChild(eye);
    };
    tryOne(0);
  }

  // Зомби: крупно и по центру, босс крупнее прочих
  const foes = view.foes || [];
  foes.slice(0, 5).forEach((foe, index) => {
    const span = STAGE_W / (foes.length + 1);
    const at = span * (index + 1);
    const tall = foe.boss ? 210 : 170;
    if (foe.art) {
      const body = document.createElementNS(
        "http://www.w3.org/2000/svg", "image"
      );
      body.setAttributeNS(
        "http://www.w3.org/1999/xlink", "href", foe.art
      );
      body.setAttribute("x", at - tall * 0.3);
      body.setAttribute("y", B - tall + 24);
      body.setAttribute("width", tall * 0.6);
      body.setAttribute("height", tall);
      body.setAttribute("preserveAspectRatio", "xMidYMax meet");
      body.setAttribute("class", "stage-foe" + (foe.boss ? " boss" : ""));
      // Картинки может не оказаться. В SVG сорванная ссылка оставляет
      // значок битого файла — в комнате это выглядит как сломанный
      // экран, а не как зомби. Рисуем вместо неё фигуру
      body.addEventListener("error", () => {
        body.remove();
        svg.appendChild(stageFigure(at, B, tall, foe));
      });
      svg.appendChild(body);
    } else {
      svg.appendChild(stageFigure(at, B, tall, foe));
    }
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    bar.setAttribute("x", at - 26);
    bar.setAttribute("y", B - tall + 14);
    bar.setAttribute("width", 52 * Math.max(0, foe.percent) / 100);
    bar.setAttribute("height", 5);
    bar.setAttribute("class", "stage-foe-hp");
    svg.appendChild(bar);
  });

  // Что лежит на полу: ящик, который можно забрать
  const loot = view.pickup;
  if (loot && !loot.have) {
    const crate = document.createElementNS(
      "http://www.w3.org/2000/svg", "g"
    );
    crate.setAttribute(
      "class", "stage-loot" + (loot.can_take ? "" : " shut")
    );
    crate.setAttribute(
      "transform", "translate(" + (STAGE_W - 150) + "," + (STAGE_H - 96) + ")"
    );
    const lid = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    lid.setAttribute("width", 62);
    lid.setAttribute("height", 46);
    lid.setAttribute("rx", 5);
    lid.setAttribute("class", "stage-crate");
    crate.appendChild(lid);
    const mark = document.createElementNS("http://www.w3.org/2000/svg", "text");
    mark.setAttribute("x", 31);
    mark.setAttribute("y", 30);
    mark.setAttribute("class", "stage-crate-mark");
    mark.textContent = loot.can_take ? "📦" : "🔒";
    crate.appendChild(mark);
    const hint = document.createElementNS("http://www.w3.org/2000/svg", "title");
    hint.textContent = loot.title + (loot.can_take ? "" : " — " + (loot.why || ""));
    crate.appendChild(hint);
    crate.addEventListener("click", () => {
      if (loot.can_take) blackoutAction({ action: "take" });
      else popup("Станция", loot.title + ". " + (loot.why || "Пока не взять."));
    });
    svg.appendChild(crate);
  }

  box.appendChild(svg);

  const said = document.createElement("p");
  said.className = "stage-said";
  said.textContent = "Смотрим на " + (view.facing_title || "станцию")
    + (view.locked ? " · " + view.locked : "");
  box.appendChild(said);
  return box;
}

/** Джойстик: толкнул в сторону — пошёл в ту дверь.
 *
 * Подземелье узловое, а палец у человека один. Поэтому вместо списка
 * дверей — круг: ручка тянется в сторону, и подсвечивается та дверь,
 * которая в этой стороне лежит на схеме. Отпустил — пошёл.
 */
/** Шкала перехода: нажал «вперёд» — идёшь десять секунд.
 *
 * Шаг тут не мгновенный, и человек должен это видеть, а не гадать:
 * полоса наливается от нуля до полного, под ней — сколько осталось.
 */
function blackoutWalkBar(data) {
  const box = document.createElement("div");
  box.className = "walkbar";
  const track = document.createElement("div");
  track.className = "walkbar-track";
  const fill = document.createElement("div");
  fill.className = "walkbar-fill";
  track.appendChild(fill);
  const said = document.createElement("span");
  said.className = "walkbar-said";
  box.append(track, said);

  const going = data.going;
  if (!going) {
    // В бою шкала стоит на месте и зовёт не идти, а драться: выходы из
    // занятой комнаты всё равно закрыты
    said.textContent = data.fight ? "Выходы перекрыты" : "Готов идти";
    fill.style.width = "0%";
    return box;
  }
  const whole = Math.max(1, (data.room && data.room.seconds) || 10);
  const paint = () => {
    const left = Math.max(
      0, (going.arrive_at || 0) - Math.floor(Date.now() / 1000)
    );
    fill.style.width = Math.round(100 * (whole - left) / whole) + "%";
    said.textContent = left
      ? "→ " + (going.name || "переход") + " · " + left + " с"
      : "Пришли";
    if (!left && blackoutWalkTimer) {
      clearInterval(blackoutWalkTimer);
      blackoutWalkTimer = null;
      // Время вышло — спрашиваем новую комнату сейчас, а не на
      // следующем такте опроса. Иначе шкала уже полная, а взгляд ещё
      // показывает ту комнату, из которой вышли: экран врёт
      // секунду-другую ровно в тот миг, когда на него и смотрят
      loadBlackout();
    }
  };
  if (blackoutWalkTimer) clearInterval(blackoutWalkTimer);
  paint();
  blackoutWalkTimer = setInterval(paint, 250);
  return box;
}

let blackoutWalkTimer = null;

/** Зомби без картинки: голова, корпус и ноги. Силуэт, но свой. */
function stageFigure(at, bottom, tall, foe) {
  const box = document.createElementNS("http://www.w3.org/2000/svg", "g");
  box.setAttribute("class", "stage-foe shape" + (foe.boss ? " boss" : ""));
  const head = document.createElementNS(
    "http://www.w3.org/2000/svg", "circle"
  );
  head.setAttribute("cx", at);
  head.setAttribute("cy", bottom - tall + 44);
  head.setAttribute("r", tall * 0.11);
  box.appendChild(head);
  const body = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  body.setAttribute("x", at - tall * 0.16);
  body.setAttribute("y", bottom - tall + 44 + tall * 0.11);
  body.setAttribute("width", tall * 0.32);
  body.setAttribute("height", tall * 0.62);
  body.setAttribute("rx", tall * 0.1);
  box.appendChild(body);
  const title = document.createElementNS(
    "http://www.w3.org/2000/svg", "title"
  );
  title.textContent = foe.name || "Зомби";
  box.appendChild(title);
  return box;
}

/** Джойстик: четыре шага и два поворота.
 *
 * Шаг считается от взгляда, а не от карты: «вперёд» — это туда, куда
 * боец смотрит. Поэтому на кнопках стороны не света, а свои — вперёд,
 * назад, влево, вправо, — и два поворота, после которых боец стоит на
 * месте, но видит другое.
 */
function blackoutStickBox(data) {
  const box = document.createElement("section");
  box.className = "stick-box";
  const view = data.view || {};
  const sides = view.sides || {};
  const walking = Boolean(data.walking);

  const pad = document.createElement("div");
  pad.className = "stick-pad";

  const place = (where, sign, title, cls) => {
    const side = sides[where] || {};
    const key = document.createElement("button");
    key.type = "button";
    key.className = "stick-key " + cls
      + (side.wall ? " wall" : "")
      + (side.danger ? " danger" : "")
      + (!side.wall && !side.can_go ? " shut" : "");
    key.textContent = sign;
    key.disabled = walking || Boolean(side.wall);
    key.title = side.wall
      ? title + ": стена"
      : title + ": " + (side.name || "проход")
        + (side.can_go ? " · " + (side.seconds || 10) + " с" : " — закрыто");
    key.addEventListener("click", () => {
      if (side.wall) return;
      if (!side.can_go) return popup("Станция", key.title);
      blackoutWalk(data, side.room);
    });
    pad.appendChild(key);
  };

  place("left", "←", "Влево", "key-left");
  place("ahead", "↑", "Вперёд", "key-up");
  place("right", "→", "Вправо", "key-right");
  place("behind", "↓", "Назад", "key-down");

  [["left", "⟲", "Повернуться налево"],
   ["right", "⟳", "Повернуться направо"]].forEach(([where, sign, title]) => {
    const key = document.createElement("button");
    key.type = "button";
    key.className = "stick-key key-turn key-turn-" + where;
    key.textContent = sign;
    key.title = title;
    key.disabled = walking;
    key.addEventListener(
      "click", () => blackoutAction({ action: "turn", where: where })
    );
    pad.appendChild(key);
  });

  const said = document.createElement("p");
  said.className = "stick-said";
  said.textContent = walking
    ? "В пути"
    : "Смотрим на " + (view.facing_title || "станцию");
  box.append(pad, said);

  const foot = document.createElement("div");
  foot.className = "thing-buttons";
  if (data.leader && data.me && data.leader === data.me && data.party > 1) {
    foot.appendChild(
      button(blackoutAlone ? "Идти одному" : "Вести отряд", {
        secondary: blackoutAlone,
        hint: blackoutAlone
          ? "Отряд остаётся на месте: идёшь сам."
          : "Кто стоит рядом и может пройти в ту же дверь — идёт следом.",
        onClick: () => {
          blackoutAlone = !blackoutAlone;
          renderBlackout(blackoutData, true);
        },
      })
    );
  }
  if (foot.children.length) box.appendChild(foot);
  return box;
}

/** Миникарта этажа: комнаты открываются по мере того, как в них входят.
 *
 * Рисуется не точками, а комнатами: скруглённый прямоугольник, коридор
 * между ними, код комнаты и фишки тех, кто там стоит. Непройденное
 * видно пунктиром — «ход есть, а что за ним, неизвестно».
 */
function blackoutMapBox(map) {
  const box = document.createElement("section");
  box.className = "minimap";

  const head = document.createElement("header");
  head.className = "minimap-head";
  head.textContent = map.title || "Этаж";
  box.appendChild(head);

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const rooms = map.rooms || [];
  if (!rooms.length) return box;
  // Схема рисуется по своим комнатам, а не по всему холсту: иначе
  // первый этаж тонет в пустоте, где ещё ничего не открыто
  const pad = 110;
  const xs = rooms.map((one) => one.x);
  const ys = rooms.map((one) => one.y);
  const left = Math.min.apply(null, xs) - pad;
  const top = Math.min.apply(null, ys) - pad;
  const wide = Math.max.apply(null, xs) - left + pad;
  const high = Math.max.apply(null, ys) - top + pad;
  svg.setAttribute("viewBox", [left, top, wide, high].join(" "));
  svg.setAttribute("class", "minimap-canvas");

  (map.links || []).forEach((link) => {
    const a = rooms.find((one) => one.code === link.a);
    const b = rooms.find((one) => one.code === link.b);
    if (!a || !b) return;
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", a.x);
    line.setAttribute("y1", a.y);
    line.setAttribute("x2", b.x);
    line.setAttribute("y2", b.y);
    line.setAttribute(
      "class", "minimap-hall" + (a.visited && b.visited ? "" : " fog")
    );
    svg.appendChild(line);
  });

  const W = 86;
  const H = 56;
  rooms.forEach((one) => {
    const cell = document.createElementNS("http://www.w3.org/2000/svg", "g");
    cell.setAttribute(
      "class",
      "minimap-room"
      + (one.here ? " here" : "")
      + (one.visited ? "" : " fog")
      + (one.danger ? " danger" : "")
      + (one.cleared ? " done" : "")
      + (one.goal ? " goal" : "")
    );
    const plate = document.createElementNS(
      "http://www.w3.org/2000/svg", "rect"
    );
    plate.setAttribute("x", one.x - W / 2);
    plate.setAttribute("y", one.y - H / 2);
    plate.setAttribute("width", W);
    plate.setAttribute("height", H);
    plate.setAttribute("rx", 12);
    plate.setAttribute("class", "minimap-plate");
    cell.appendChild(plate);

    const tag = document.createElementNS("http://www.w3.org/2000/svg", "text");
    tag.setAttribute("x", one.x);
    tag.setAttribute("y", one.y + 6);
    tag.setAttribute("class", "minimap-code");
    tag.textContent = one.visited ? one.code : "?";
    cell.appendChild(tag);

    [[one.goal, "★", one.x + W / 2 - 12], [one.danger, "☣", one.x - W / 2 + 12]]
      .forEach(([show, sign, at]) => {
        if (!show) return;
        const mark = document.createElementNS(
          "http://www.w3.org/2000/svg", "text"
        );
        mark.setAttribute("x", at);
        mark.setAttribute("y", one.y - H / 2 + 18);
        mark.setAttribute("class", "minimap-mark");
        mark.textContent = sign;
        cell.appendChild(mark);
      });

    // Лестницы: куда ведёт ход на другой этаж. Соседний этаж на этой
    // схеме не нарисовать, поэтому его называют словами: «вверх или
    // вниз и на какой» — иначе по станции не сориентироваться.
    // Плашка под подписью кроет коридор, чтобы линия не перечёркивала
    // буквы
    (one.stairs || []).forEach((step, index) => {
      const said = (step.up ? "↑ " : "↓ ") + step.title;
      const at = one.y + H / 2 + 6 + index * 17;
      const wide = said.length * 7.4 + 10;
      const back = document.createElementNS(
        "http://www.w3.org/2000/svg", "rect"
      );
      back.setAttribute("x", one.x - wide / 2);
      back.setAttribute("y", at);
      back.setAttribute("width", wide);
      back.setAttribute("height", 16);
      back.setAttribute("rx", 5);
      back.setAttribute("class", "minimap-stairs-plate");
      cell.appendChild(back);
      const note = document.createElementNS(
        "http://www.w3.org/2000/svg", "text"
      );
      note.setAttribute("x", one.x);
      note.setAttribute("y", at + 12);
      note.setAttribute("class", "minimap-stairs");
      note.textContent = said;
      cell.appendChild(note);
    });

    // Стрелка: где стою я и куда смотрю. Без неё схема говорит, где
    // отряд, но не говорит, что у бойца перед глазами
    const me = (one.party || []).find((who) => who.me);
    if (me && me.facing) {
      const spin = {north: 0, east: 90, south: 180, west: 270}[me.facing] || 0;
      const arrow = document.createElementNS(
        "http://www.w3.org/2000/svg", "path"
      );
      arrow.setAttribute("d", "M0,-15 L10,9 L0,3 L-10,9 Z");
      arrow.setAttribute("class", "minimap-arrow");
      arrow.setAttribute(
        "transform",
        "translate(" + one.x + "," + (one.y - 17) + ") scale(0.75) rotate("
        + spin + ")"
      );
      cell.appendChild(arrow);
    }

    // Фишки отряда: кто в этой комнате стоит. Своя — светлая
    (one.party || []).forEach((who, index) => {
      const at = one.x - W / 2 + 16 + index * 20;
      const chip = document.createElementNS(
        "http://www.w3.org/2000/svg", "circle"
      );
      chip.setAttribute("cx", at);
      chip.setAttribute("cy", one.y + H / 2 - 10);
      chip.setAttribute("r", 9);
      chip.setAttribute(
        "class",
        "minimap-chip" + (who.me ? " me" : "")
        + (who.down ? " down" : "") + (who.walking ? " walking" : "")
      );
      cell.appendChild(chip);
      const letter = document.createElementNS(
        "http://www.w3.org/2000/svg", "text"
      );
      letter.setAttribute("x", at);
      letter.setAttribute("y", one.y + H / 2 - 6);
      letter.setAttribute("class", "minimap-letter");
      letter.textContent = who.mark;
      cell.appendChild(letter);
    });
    svg.appendChild(cell);
  });
  box.appendChild(svg);

  // Кто на других этажах — списком: на этой схеме их не видно
  const away = (blackoutData && blackoutData.elsewhere) || [];
  if (away.length) {
    const said = document.createElement("p");
    said.className = "minimap-said";
    said.textContent = "На других этажах: "
      + away.map((one) => one.name + " · " + one.layer).join(", ");
    box.appendChild(said);
  }
  return box;
}

// ---------- барбершоп и салон красоты: полка образов ----------
//
// Экран один, а домов два: в барбершопе мужские лица, в салоне женские.
// Смотрят полку все, берут с неё только своего пола — кнопка гаснет и
// говорит почему. Переключаются между своими в карточке, и там это
// бесплатно: торговли в карточке больше нет.

let barberData = null;

async function openBarber() {
  showTab("barber");
}

async function loadBarber() {
  try {
    const response = await fetch("api/barber", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Дом не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderBarber(data);
  } catch (error) {
    el("barber-note").textContent = error.message;
  }
}

async function barberAction(payload) {
  try {
    const data = await post("api/barber", payload);
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderBarber(data);
  } catch (error) {
    popup("Образы", error.message);
    await loadBarber();
  }
}

function renderBarber(data) {
  barberData = data;
  el("barber-title").textContent = data.title || "Образы";
  el("barber-note").textContent = data.said || data.note || "";
  el("shop-purse-barber").textContent = "";
  el("shop-purse-barber").appendChild(purse(data.credits || 0));

  const body = el("barber-body");
  body.textContent = "";
  const grid = document.createElement("div");
  grid.className = "look-grid";
  // Плитка та же, что в гардеробе, а нажатие другое: в карточке
  // образ надевают, здесь покупают
  (data.shelf || []).forEach((look) =>
    grid.appendChild(lookTile(look, buyLook))
  );
  body.appendChild(grid);
}

async function buyLook(look) {
  if (busy) return;
  if (!look.can_buy) {
    popup("Образы", look.why || "Этот образ взять нельзя.");
    return;
  }
  const ok = await confirmAction(
    "Купить образ «" + look.title + "» за " + num(look.price) + " кредитов?" +
      "\n\nОн станет твоим навсегда и сразу наденется. Переключаться " +
      "между своими можно в карточке, бесплатно."
  );
  if (!ok) return;
  busy = true;
  try {
    await barberAction({ action: "buy", code: look.code });
    shopData = null; // кредитов стало меньше
  } finally {
    busy = false;
  }
}

// ---------- школа боевых искусств: приём за дела в бою ----------
//
// Вкладок две, и они отвечают на разные вопросы. «Ваши приёмы» — что у
// бойца есть, «Обучение» — что он может взять и как идёт набор.
//
// Пока приём учится, каталог с экрана уходит: разом учат один, и
// держать перед глазами шестнадцать кнопок, из которых ни одна не
// нажимается, незачем. Набранный приём при этом место не занимает — он
// висит с кнопкой «Изучить» сколько угодно долго, и боец тем временем
// берётся за следующий.

let dojoData = null;
let dojoTab = "known";
// Фильтр каталога по цене в энергии. Ноль — все приёмы
let dojoCost = 0;
const DOJO_TABS = [
  ["known", "Ваши приёмы"],
  ["study", "Обучение"],
  // Найм живёт здесь же: школа — единственное место в городе, где
  // берут бойцов в отряд
  ["hire", "Найм бойцов"],
  // И рынок рядом с витриной: приходят сюда за одним и тем же — за
  // бойцом, — и выбирают между «нанять первого уровня» и «купить
  // выросшего». Этот выбор удобно делать, не выходя из школы
  ["market", "Трансферы"],
];

// Витрина найма приезжает своей дверью: её собирает не школа, а служба
// отряда, и держится она неделей, а не заходом
let hireData = null;

async function loadHire() {
  try {
    const response = await fetch("api/hire", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Витрина не отвечает.");
    hireData = await response.json();
    if (hireData.card) render(hireData.card, true);
    if (dojoTab === "hire") renderDojo(dojoData || {});
  } catch (error) {
    el("dojo-note").textContent = error.message;
  }
}

async function hireAction(payload) {
  try {
    hireData = await post("api/hire", payload);
    haptic((feedback) => feedback.impactOccurred("light"));
    if (hireData.card) render(hireData.card, true);
    renderDojo(dojoData || {});
  } catch (error) {
    popup("Школа", error.message);
    await loadHire();
  }
}

/** Вкладка «Найм бойцов»: трое на неделю, цена и пересмотр. */
function dojoHireBox() {
  const box = document.createElement("section");
  box.className = "shelf";
  const data = hireData;
  if (!data) {
    const wait = document.createElement("p");
    wait.className = "thing-note";
    wait.textContent = "Школа смотрит, кто пришёл наниматься…";
    box.appendChild(wait);
    return box;
  }

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Кандидаты недели · отряд " + data.squad + " из " + data.limit;
  box.appendChild(head);

  // Чем платить — тем же переключателем, что в лавке и в зале: школа
  // берёт карту, и счёт для неё такие же деньги, как наличные
  box.appendChild(walletBar(data.purse, loadHire));

  (data.cards || []).forEach((one) => box.appendChild(recruitCard(one, data)));

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = data.note || "";
  box.appendChild(note);

  // Пересмотр — внизу и вторичной кнопкой: это трата, а не выбор. На
  // исходе недели цена на ней и остаток говорят сами за себя
  const more = document.createElement("div");
  more.className = "shelf-foot";
  more.appendChild(
    button(
      data.rolls_left
        ? "Посмотреть других · " + data.roll_price + " 💰"
        : "Пересмотры кончились",
      {
        secondary: true,
        disabled: !data.rolls_left || !data.roll_affordable,
        hint: data.rolls_left
          ? "На это не хватает денег в выбранном кошельке."
          : "Новые бойцы придут в понедельник.",
        onClick: () => hireAction({ action: "reroll" }),
      }
    )
  );
  if (data.rolls_left) {
    const left = document.createElement("p");
    left.className = "thing-note";
    left.textContent = "Пересмотров на этой неделе: " + data.rolls_left;
    more.appendChild(left);
  }
  box.appendChild(more);
  return box;
}

/** Кандидат на витрине: лицо, класс, звёзды и цена. */
function recruitCard(one, data) {
  const card = document.createElement("article");
  card.className = "recruit" + (one.taken ? " taken" : "");

  const pic = document.createElement("img");
  pic.className = "recruit-face";
  pic.alt = "";
  pic.loading = "lazy";
  pic.decoding = "async";
  pic.addEventListener("error", () => {
    const mark = document.createElement("span");
    mark.className = "recruit-face emoji";
    mark.textContent = one.class_emoji;
    pic.replaceWith(mark);
  });
  pic.src = one.face;
  card.appendChild(pic);

  const body = document.createElement("div");
  body.className = "recruit-body";
  const name = document.createElement("h3");
  name.className = "recruit-name";
  name.textContent = one.name;
  const said = document.createElement("p");
  said.className = "recruit-said";
  said.textContent =
    one.class_emoji + " " + one.class_title + " · " + starMark(one.stars);
  body.append(name, said);

  body.appendChild(
    one.taken
      ? Object.assign(document.createElement("p"), {
          className: "recruit-said",
          textContent: "Уже в твоём отряде",
        })
      : button(one.price + " 💰 нанять", {
          neon: true,
          disabled: !one.affordable || data.squad >= data.limit,
          hint:
            data.squad >= data.limit
              ? "В отряде нет места."
              : "На этого бойца не хватает денег в выбранном кошельке.",
          onClick: () => hireAction({ action: "hire", slot: one.slot }),
        })
  );
  card.appendChild(body);
  return card;
}

// ---------- трансферный рынок школы ----------
//
// Три полки и три разных вопроса: кого можно купить, кого просят у
// меня и что я сам предложил. Свалить их в одну значило бы заставить
// искать своё среди чужого — а своё тут самое срочное: предложение
// ждёт ответа, и пока его нет, сделка висит.
//
// Цену и доплату набирают руками, потому что торг — это и есть
// числа. Выбор бойца — пузырями: их мало, шесть от силы, и выпадающий
// список ради шести строк был бы лишней дверью.

let transferData = null;
// Что набрано в форме продажи: кого выставляем и за сколько
let sellWho = 0;
let sellPrice = "";
// По какому лоту составляется обмен, кого кладём и сколько доплаты
let swapLot = 0;
let swapGive = 0;
let swapExtra = "";

async function loadTransfers() {
  try {
    const response = await fetch("api/transfers", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Рынок не отвечает.");
    transferData = await response.json();
    if (transferData.card) render(transferData.card, true);
    if (dojoTab === "market") renderDojo(dojoData || {});
  } catch (error) {
    el("dojo-note").textContent = error.message;
  }
}

async function transferAction(payload) {
  try {
    transferData = await post("api/transfers", payload);
    haptic((feedback) => feedback.impactOccurred("light"));
    // Форма сделала своё дело и закрывается: оставленная открытой, она
    // предложила бы повторить то, что уже случилось
    swapLot = 0;
    swapGive = 0;
    swapExtra = "";
    if (transferData.card) render(transferData.card, true);
    renderDojo(dojoData || {});
  } catch (error) {
    popup("Трансферы", error.message);
    await loadTransfers();
  }
}

/** Вкладка «Трансферы»: продать своего, свои лоты, предложения, рынок. */
function dojoTransferBox() {
  const wrap = document.createElement("div");
  const data = transferData;
  if (!data) {
    const wait = document.createElement("p");
    wait.className = "thing-note";
    wait.textContent = "Школа поднимает трансферные бумаги…";
    wrap.appendChild(wait);
    return wrap;
  }

  wrap.appendChild(transferSellBox(data));
  if ((data.mine || []).length) wrap.appendChild(transferMineBox(data));
  if ((data.offers || []).length) wrap.appendChild(transferOffersBox(data));
  wrap.appendChild(transferLotsBox(data));
  return wrap;
}

/** Строка бойца на рынке: лицо, имя, класс, уровень и звёзды. */
function transferFace(one) {
  const row = document.createElement("div");
  row.className = "recruit";

  const pic = document.createElement("img");
  pic.className = "recruit-face";
  pic.alt = "";
  pic.loading = "lazy";
  pic.decoding = "async";
  pic.addEventListener("error", () => {
    const mark = document.createElement("span");
    mark.className = "recruit-face emoji";
    mark.textContent = one.class_emoji;
    pic.replaceWith(mark);
  });
  pic.src = one.face;
  row.appendChild(pic);

  const body = document.createElement("div");
  body.className = "recruit-body";
  const name = document.createElement("h3");
  name.className = "recruit-name";
  name.textContent = one.name;
  const said = document.createElement("p");
  said.className = "recruit-said";
  said.textContent =
    one.class_emoji +
    " " +
    one.class_title +
    " · " +
    one.level +
    " ур. · " +
    starMark(one.stars);
  body.append(name, said);
  row.appendChild(body);
  return row;
}

/** Полка «Выставить своего»: кого и за сколько. */
function transferSellBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Выставить своего бойца";
  box.appendChild(head);

  const free = data.free || [];
  if (!free.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent =
      "Свободных бойцов нет. На рынок идут только те, кто не держит " +
      "точку и не лежит в больнице.";
    box.appendChild(empty);
    return box;
  }

  const who = document.createElement("div");
  who.className = "bubbles";
  who.id = "market-who";
  free.forEach((one) => {
    who.appendChild(
      chip(one.name + " · " + one.level + " ур.", sellWho === one.id, () => {
        sellWho = one.id;
        renderDojo(dojoData || {});
      })
    );
  });
  box.appendChild(field("Кого продаём", who));

  const price = document.createElement("input");
  price.type = "number";
  price.inputMode = "numeric";
  price.min = String(data.min_price);
  price.max = String(data.max_price);
  price.className = "field-input";
  price.id = "market-price";
  price.value = sellPrice;
  box.appendChild(
    field("Цена, 💰 (от " + data.min_price + ")", price)
  );

  const foot = document.createElement("div");
  foot.className = "shelf-foot";
  // Кнопка оживает по ходу набора, а не после перерисовки: перерисовка
  // на каждой цифре отняла бы у поля курсор, и цену набирали бы с
  // третьей попытки
  const put = button("Выставить на рынок", {
    neon: true,
    onClick: () => {
      if (!sellWho || !Number(price.value || 0)) return;
      sellPrice = "";
      transferAction({
        action: "put_up",
        npc: sellWho,
        price: Number(price.value || 0),
      });
    },
  });
  put.disabled = !sellWho || !sellPrice;
  price.addEventListener("input", () => {
    sellPrice = price.value;
    put.disabled = !sellWho || !sellPrice;
  });
  foot.appendChild(put);
  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = data.note || "";
  foot.appendChild(note);
  box.appendChild(foot);
  return box;
}

/** Полка «Мои лоты»: что выставлено и кто что предложил. */
function transferMineBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Мои лоты";
  box.appendChild(head);

  (data.mine || []).forEach((lot) => {
    const card = transferFace(lot);
    const body = card.querySelector(".recruit-body");
    const price = document.createElement("p");
    price.className = "recruit-said";
    price.textContent = "Цена " + lot.price + " 💰";
    body.appendChild(price);
    body.appendChild(
      button("Снять с рынка", {
        secondary: true,
        onClick: () => transferAction({ action: "take_down", npc: lot.id }),
      })
    );
    box.appendChild(card);

    (lot.bids || []).forEach((bid) => {
      const row = document.createElement("article");
      row.className = "recruit bid";
      const said = document.createElement("div");
      said.className = "recruit-body";
      const who = document.createElement("h3");
      who.className = "recruit-name";
      who.textContent = bid.buyer;
      const what = document.createElement("p");
      what.className = "recruit-said";
      // Что именно предложили: бойца с доплатой, одного бойца или
      // одни деньги — три разных ответа, и писать их надо по-разному
      what.textContent = bid.give
        ? bid.give.name +
          " (" +
          bid.give.level +
          " ур. · " +
          starMark(bid.give.stars) +
          ")" +
          (bid.extra ? " и " + bid.extra + " 💰" : "")
        : bid.extra + " 💰";
      said.append(who, what);
      said.appendChild(
        button("Принять", {
          neon: true,
          onClick: () => transferAction({ action: "accept", bid: bid.id }),
        })
      );
      said.appendChild(
        button("Отклонить", {
          secondary: true,
          onClick: () => transferAction({ action: "decline", bid: bid.id }),
        })
      );
      row.appendChild(said);
      box.appendChild(row);
    });
  });
  return box;
}

/** Полка «Мои предложения»: что я предложил и чем могу забрать назад. */
function transferOffersBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Мои предложения";
  box.appendChild(head);

  (data.offers || []).forEach((one) => {
    const card = transferFace(one.lot);
    const body = card.querySelector(".recruit-body");
    const what = document.createElement("p");
    what.className = "recruit-said";
    what.textContent =
      "Предложено: " +
      (one.give ? one.give.name : "") +
      (one.give && one.extra ? " и " : "") +
      (one.extra ? one.extra + " 💰" : "");
    body.appendChild(what);
    body.appendChild(
      button("Отозвать", {
        secondary: true,
        onClick: () => transferAction({ action: "withdraw", bid: one.id }),
      })
    );
    box.appendChild(card);
  });
  return box;
}

/** Полка «Кого продают»: чужие лоты, выкуп и обмен. */
function transferLotsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Кого продают · отряд " + data.squad + " из " + data.limit;
  box.appendChild(head);

  const lots = data.lots || [];
  if (!lots.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent = "Сейчас никого не продают. Загляни позже.";
    box.appendChild(empty);
    return box;
  }

  lots.forEach((lot) => {
    const card = transferFace(lot);
    const body = card.querySelector(".recruit-body");
    const whose = document.createElement("p");
    whose.className = "recruit-said";
    whose.textContent = "Хозяин: " + lot.owner;
    body.appendChild(whose);
    body.appendChild(
      button(lot.price + " 💰 купить", {
        neon: true,
        disabled: !lot.can_buy,
        hint: lot.why,
        onClick: () => transferAction({ action: "buy", npc: lot.id }),
      })
    );
    // Причина — строкой под кнопкой, а не подсказкой на ней: погасшая
    // кнопка не нажимается, и всплывашку с объяснением никто не увидит
    if (lot.why) {
      const why = document.createElement("p");
      why.className = "thing-note";
      why.textContent = lot.why;
      body.appendChild(why);
    }
    body.appendChild(
      button(swapLot === lot.id ? "Не менять" : "Предложить обмен", {
        secondary: true,
        onClick: () => {
          swapLot = swapLot === lot.id ? 0 : lot.id;
          swapGive = 0;
          swapExtra = "";
          renderDojo(dojoData || {});
        },
      })
    );
    box.appendChild(card);
    if (swapLot === lot.id) box.appendChild(transferSwapForm(data, lot));
  });
  return box;
}

/** Форма обмена под лотом: кого отдаём и сколько доплачиваем. */
function transferSwapForm(data, lot) {
  const box = document.createElement("div");
  box.className = "shelf-foot";
  box.id = "market-swap";

  const free = data.free || [];
  const who = document.createElement("div");
  who.className = "bubbles";
  who.appendChild(
    chip("Только деньги", !swapGive, () => {
      swapGive = 0;
      renderDojo(dojoData || {});
    })
  );
  free.forEach((one) => {
    who.appendChild(
      chip(one.name + " · " + one.level + " ур.", swapGive === one.id, () => {
        swapGive = one.id;
        renderDojo(dojoData || {});
      })
    );
  });
  box.appendChild(field("Кого отдаём", who));

  const extra = document.createElement("input");
  extra.type = "number";
  extra.inputMode = "numeric";
  extra.min = "0";
  extra.max = String(data.max_price);
  extra.className = "field-input";
  extra.id = "market-extra";
  extra.value = swapExtra;
  box.appendChild(field("Доплата, 💰", extra));

  // Пустое предложение отказала бы и служба, но отказ после нажатия
  // хуже погашенной кнопки: тут и так видно, чего не хватает
  const send = button("Отправить предложение", {
    neon: true,
    onClick: () => {
      if (!swapGive && !Number(extra.value || 0)) return;
      transferAction({
        action: "offer",
        npc: lot.id,
        give: swapGive,
        extra: Number(extra.value || 0),
      });
    },
  });
  send.disabled = !swapGive && !Number(swapExtra || 0);
  extra.addEventListener("input", () => {
    swapExtra = extra.value;
    send.disabled = !swapGive && !Number(swapExtra || 0);
  });
  box.appendChild(send);
  return box;
}

// ---------- суд: дела об угоне ----------
//
// Судья видит список дел и выносит приговор одной кнопкой: мера на ней
// написана заранее. Остальные видят только свои приговоры и долг.

let courtData = null;

async function openCourt() {
  showTab("court");
}

async function loadCourt() {
  try {
    const response = await fetch("api/court", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Суд не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderCourt(data);
  } catch (error) {
    el("court-note").textContent = error.message;
  }
}

async function courtAction(payload) {
  try {
    const data = await post("api/court", payload);
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderCourt(data);
    if (data.said) popup("Суд", data.said);
  } catch (error) {
    popup("Суд", error.message);
    await loadCourt();
  }
}

function renderCourt(data) {
  courtData = data;
  el("court-title").textContent = "⚖️ " + data.title;
  el("court-note").textContent = data.said || data.note || "";

  const body = el("court-body");
  body.textContent = "";
  (data.cases || []).forEach((one) => body.appendChild(caseBox(one)));
  if ((data.mine || []).length) body.appendChild(myVerdictsBox(data));
  body.appendChild(ladderBox(data));
}

/** Дело к рассмотрению: кто, что увёл и что за это положено. */
function caseBox(one) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "⚖️ " + one.thief + " · " + one.plate;
  box.appendChild(head);

  box.appendChild(
    paperRows([
      ["Хозяин", one.owner],
      ["Машина", one.title || one.code],
      ["Угон по счёту", String(one.times)],
      ["Машина изъята", one.seized ? "да" : "нет"],
      ["Мера", one.sentence],
    ])
  );

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Вынести приговор", {
      onClick: () => askConfirm(
        "⚖️ Приговор",
        one.thief + ": " + one.sentence + ". Выносим?",
      ).then((ok) => ok && courtAction({ action: "sentence", case: one.id })),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Свои приговоры: что вынесли и исполнено ли. */
function myVerdictsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "📜 Твои приговоры";
  box.appendChild(head);

  data.mine.forEach((one) => {
    const row = document.createElement("div");
    row.className = "bracket-side";
    const name = document.createElement("span");
    name.className = "bracket-name";
    name.textContent = one.plate + " · " + one.sentence;
    const mark = document.createElement("span");
    mark.className = "bracket-mark";
    mark.textContent = one.served ? "исполнен" : "ждёт";
    row.append(name, mark);
    box.appendChild(row);
  });

  if (data.debt) {
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = "Долг по штрафу — " + num(data.debt)
      + " 💰. Счёт заблокирован, пока он не погашен.";
    box.appendChild(said);
  }
  return box;
}

/** Лестница наказаний: за первый угон, за второй, за третий и дальше. */
function ladderBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "📏 Чем кончается угон";
  box.appendChild(head);
  box.appendChild(
    paperRows((data.ladder || []).map((one) => [
      one.times === (data.ladder || []).length
        ? one.times + "-й и дальше"
        : one.times + "-й угон",
      one.jail_hours
        ? num(one.fine) + " 💰 и " + one.jail_hours + " ч"
        : num(one.fine) + " 💰",
    ]))
  );
  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = "Штраф берут со счёта. Нет счёта — из наличных; не "
    + "хватило и там — час решётки за каждые " + num(data.extra_per) + " 💰.";
  box.appendChild(said);
  return box;
}

// ---------- автомойка: номера машин ----------
//
// Мыть машины город пока обещает, а номера перебивает уже сейчас. Это
// и весь экран: свои машины, их знаки и цена нового.

let washData = null;

async function openWash() {
  showTab("wash");
}

async function loadWash() {
  try {
    const response = await fetch("api/wash", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Мойка не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderWash(data);
  } catch (error) {
    el("wash-note").textContent = error.message;
  }
}

async function washAction(payload) {
  try {
    const data = await post("api/wash", payload);
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    renderWash(data);
    if (data.said) popup("Автомойка", data.said);
  } catch (error) {
    popup("Автомойка", error.message);
    await loadWash();
  }
}

function renderWash(data) {
  washData = data;
  el("wash-title").textContent = "🧽 " + data.title;
  el("wash-note").textContent = data.said || data.note || "";
  el("shop-purse-wash").textContent = "";
  el("shop-purse-wash").appendChild(purse(data.credits || 0));

  const body = el("wash-body");
  body.textContent = "";
  body.appendChild(walletBar(data.purse, loadWash));
  (data.cars || []).forEach((one) => body.appendChild(plateBox(one, data)));
}

/** Машина на мойке: номер крупно, прошлое строкой и кнопка. */
function plateBox(one, data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = one.title;
  box.appendChild(head);

  const plate = document.createElement("div");
  plate.className = "plate" + (one.wanted ? " wanted" : "");
  plate.textContent = one.plate || "без номера";
  box.appendChild(plate);

  if (one.stolen) {
    const said = document.createElement("p");
    said.className = "thing-note";
    said.textContent = one.wanted
      ? "Машина в розыске: полиция изымет её при первой проверке."
      : "Машина числится угнанной. Хозяин заявит — её начнут искать.";
    box.appendChild(said);
  }

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Перебить номер · " + num(data.price) + " 💰", {
      disabled: !one.can_restamp,
      hint: one.why,
      onClick: () => washAction({ action: "restamp", code: one.code }),
    })
  );
  box.appendChild(buttons);
  return box;
}

async function openDojo() {
  showTab("dojo");
}

async function loadDojo() {
  try {
    const response = await fetch("api/dojo", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Школа не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderDojo(data);
  } catch (error) {
    el("dojo-note").textContent = error.message;
  }
}

async function dojoAction(payload) {
  try {
    const data = await post("api/dojo", payload);
    haptic((feedback) => feedback.impactOccurred("light"));
    if (data.card) render(data.card, true);
    renderDojo(data);
  } catch (error) {
    popup("Школа", error.message);
    await loadDojo();
  }
}

function pickDojoTab(name) {
  dojoTab = name;
  if (dojoData) renderDojo(dojoData);
}

function renderDojo(data) {
  dojoData = data;
  // У найма и трансферов своя дверь и свои ответы: «боец выставлен»
  // приходит оттуда, а не из школы. Писать надо то, что сказал
  // последний ответ, иначе он теряется молча, и игрок жмёт второй раз
  const own =
    dojoTab === "hire" ? hireData : dojoTab === "market" ? transferData : null;
  el("dojo-note").textContent =
    (own && own.said) || data.said || data.note || "";

  const tabs = el("dojo-tabs");
  tabs.textContent = "";
  // Та же сегментированная дорожка, что в клубе: переключатель
  // разделов в городе один, и россыпь пузырьков рядом с ней читалась
  // бы как другой орган управления, хотя делает ровно то же
  tabs.classList.add("segments");
  DOJO_TABS.forEach(([code, label]) => {
    tabs.appendChild(chip(label, dojoTab === code, () => pickDojoTab(code)));
  });

  const body = el("dojo-body");
  body.textContent = "";
  if (dojoTab === "known") {
    body.appendChild(dojoKnownBox(data));
    body.appendChild(dojoDeedsBox(data));
    return;
  }
  if (dojoTab === "hire") {
    // Витрина приезжает своей дверью: если её ещё нет — просим и
    // дорисуем, когда придёт
    if (!hireData) loadHire();
    body.appendChild(dojoHireBox());
    return;
  }
  if (dojoTab === "market") {
    if (!transferData) loadTransfers();
    body.appendChild(dojoTransferBox());
    return;
  }
  body.appendChild(dojoStudyBox(data));
}

/** Вкладка «Ваши приёмы»: что боец знает и почём они ему. */
function dojoKnownBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  const known = data.known || [];
  head.textContent = "Приёмы · " + known.length + " из " + (data.slots || 4);
  box.appendChild(head);
  if (!known.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent =
      "Приёмов пока нет: первый даёт класс, остальные — уровень и эта " +
      "школа.";
    box.appendChild(empty);
    return box;
  }
  known.forEach((one) => box.appendChild(dojoTrickCard(one)));
  return box;
}

/** Карточка приёма: картинка, цена в энергии и что он делает. */
function dojoTrickCard(one) {
  const card = skillRow(one);
  card.querySelector(".skill-cost").textContent =
    one.price + " ⚡ · приём " + one.tier + " ступени · " + one.branch_of;
  return card;
}

/** Ведомость: что боец сделал в боях за всю жизнь. */
function dojoDeedsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Сделано в боях";
  box.appendChild(head);
  box.appendChild(
    paperRows(
      (data.deeds || []).map((one) => [
        one.title + " · " + one.branch_title,
        num(one.count),
      ])
    )
  );
  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Считается сделанное самим бойцом в любых боях. Уворот от приёма и " +
    "крит от приёма в зачёт не идут: приём себя не кормит.";
  box.appendChild(note);
  return box;
}

/** Вкладка «Обучение»: набранное, идущее и каталог. */
function dojoStudyBox(data) {
  const box = document.createElement("div");
  (data.ready || []).forEach((one) => box.appendChild(dojoReadyCard(one)));
  if (data.started) {
    box.appendChild(dojoProgressCard(data.started));
    return box;
  }
  const shelf = data.shelf || [];
  if (!shelf.length) {
    if (!(data.ready || []).length) {
      const empty = document.createElement("p");
      empty.className = "thing-note";
      empty.textContent = "Учиться больше нечему: все приёмы клуба твои.";
      box.appendChild(empty);
    }
    return box;
  }
  box.appendChild(dojoFilter(data));
  box.appendChild(dojoShelf(data));
  return box;
}

/** Набранный приём: ждёт подтверждения столько, сколько нужно. */
function dojoReadyCard(one) {
  const box = document.createElement("section");
  box.className = "shelf dojo-ready";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Набрано: можно изучить";
  box.appendChild(head);
  box.appendChild(dojoTrickCard(one));
  box.appendChild(dojoBar(one.done, one.needed));
  box.appendChild(
    paperRows([
      [one.deed_title, one.done + " из " + one.needed],
      ["Забудется", one.forget ? "«" + one.forget.title + "»" : "ничего"],
    ])
  );
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Изучить", { onClick: () => dojoAskLearn(one) })
  );
  box.appendChild(buttons);
  return box;
}

/** Приём в обучении: шкала и сколько осталось. */
function dojoProgressCard(one) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "В обучении";
  box.appendChild(head);
  box.appendChild(dojoTrickCard(one));
  box.appendChild(dojoBar(one.done, one.needed));

  const count = document.createElement("div");
  count.className = "dojo-count";
  count.textContent =
    one.deed_title + " " + num(one.done) + "/" + num(one.needed);
  box.appendChild(count);

  box.appendChild(
    paperRows([
      ["Осталось", one.left + " " + one.left_name],
      ["Забудется", one.forget ? "«" + one.forget.title + "»" : "ничего"],
    ])
  );
  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Дела считаются в любых боях. Разом учат один приём — заходи и " +
    "смотри, как идёт.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Бросить", {
      secondary: true,
      onClick: () => dojoAskStop(one),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Фильтр каталога по цене в энергии. */
function dojoFilter(data) {
  const box = document.createElement("div");
  box.className = "bubbles";
  box.appendChild(chip("Все", !dojoCost, () => pickDojoCost(0)));
  (data.costs || []).forEach((cost) => {
    box.appendChild(
      chip(cost + " ⚡", dojoCost === cost, () => pickDojoCost(cost))
    );
  });
  return box;
}

function pickDojoCost(cost) {
  dojoCost = cost;
  if (dojoData) renderDojo(dojoData);
}

/** Каталог: компактные строки с кнопкой «+». */
function dojoShelf(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  const rows = (data.shelf || []).filter(
    (one) => !dojoCost || one.price === dojoCost
  );
  head.textContent = dojoCost
    ? "Приёмы по " + dojoCost + " ⚡ · " + rows.length
    : "Можно выучить · " + rows.length;
  box.appendChild(head);
  rows.forEach((one) => box.appendChild(dojoShelfLine(one)));
  return box;
}

/** Строка каталога: значок, имя, цена, описание и кнопка «+». */
function dojoShelfLine(one) {
  const row = document.createElement("div");
  row.className = "dojo-line";

  const pic = document.createElement("div");
  pic.className = "dojo-line-pic";
  pic.appendChild(slotPicture(one, one.icon));
  row.appendChild(pic);

  const body = document.createElement("div");
  body.className = "dojo-line-body";
  const title = document.createElement("div");
  title.className = "dojo-line-title";
  title.textContent = one.title;
  const cost = document.createElement("span");
  cost.className = "dojo-line-cost";
  cost.textContent = one.price + " ⚡";
  title.appendChild(cost);
  const note = document.createElement("div");
  note.className = "dojo-line-note";
  note.textContent = one.note;
  const price = document.createElement("div");
  price.className = "dojo-line-deed";
  price.textContent = num(one.needed) + " " + one.deed_name;
  body.append(title, note, price);
  row.appendChild(body);

  const plus = document.createElement("button");
  plus.type = "button";
  plus.className = "dojo-plus";
  plus.textContent = "+";
  plus.setAttribute("aria-label", "Взять в обучение");
  plus.addEventListener("click", () => dojoAskStart(one));
  row.appendChild(plus);
  return row;
}

/** Полоска набранного: число числом, а путь — на глаз. */
function dojoBar(done, total) {
  const bar = document.createElement("div");
  bar.className = "deed-bar";
  const fill = document.createElement("div");
  fill.className = "deed-fill";
  const share = total > 0 ? Math.min(100, (done * 100) / total) : 0;
  fill.style.width = share + "%";
  bar.appendChild(fill);
  return bar;
}

/** Окно «+»: что придётся делать и сколько раз. */
function dojoAskStart(one) {
  // Это и есть карточка приёма с условиями изучения, про которую
  // спрашивает бармен: ниже написано, что делать и сколько раз
  sawCard("dojo", one.code);
  openSheet("Взять в обучение", "", true);
  const list = el("sheet-list");
  list.appendChild(dojoTrickCard(one));

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent =
    "Чтобы выучить этот приём, вам нужно будет " + one.deed_act + " " +
    num(one.needed) + " раз. Дела считаются в любых боях.";
  list.appendChild(said);
  if (one.forget) {
    const warn = document.createElement("p");
    warn.className = "fork-warn";
    warn.textContent =
      "Когда приём будет изучен, «" + one.forget.title +
      "» забудется навсегда: он стоит столько же энергии.";
    list.appendChild(warn);
  }

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.append(
    button("Начать изучать", {
      neon: true,
      onClick: () => {
        closeSheet();
        dojoAction({ action: "start", code: one.code });
      },
    }),
    button("Отмена", { secondary: true, onClick: () => closeSheet() })
  );
  list.appendChild(buttons);
}

/** Окно «Изучить»: что уйдёт и что придёт — с картинками. */
function dojoAskLearn(one) {
  openSheet(one.title, "", true);
  const list = el("sheet-list");

  const swap = document.createElement("div");
  swap.className = "dojo-swap";
  if (one.forget) {
    swap.appendChild(dojoSwapSide(one.forget, "Забудется"));
    const arrow = document.createElement("div");
    arrow.className = "dojo-swap-arrow";
    arrow.textContent = "→";
    swap.appendChild(arrow);
  }
  swap.appendChild(dojoSwapSide(one, "Выучится"));
  list.appendChild(swap);

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = one.forget
    ? "«" + one.forget.title + "» забудется навсегда: место под приём с " +
      "этой ценой одно."
    : "Место под приём с этой ценой свободно — забывать нечего.";
  list.appendChild(said);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.append(
    button("Подтвердить", {
      neon: true,
      onClick: () => {
        closeSheet();
        dojoAction({ action: "learn", code: one.code });
      },
    }),
    button("Отменить", { secondary: true, onClick: () => closeSheet() })
  );
  list.appendChild(buttons);
}

/** Одна сторона обмена: картинка приёма и подпись под ней. */
function dojoSwapSide(one, label) {
  const box = document.createElement("div");
  box.className = "dojo-swap-side";
  const tag = document.createElement("div");
  tag.className = "dojo-swap-tag";
  tag.textContent = label;
  const pic = document.createElement("div");
  pic.className = "skill-pic";
  pic.appendChild(slotPicture(one, one.icon));
  const title = document.createElement("div");
  title.className = "dojo-swap-title";
  title.textContent = one.title;
  const cost = document.createElement("div");
  cost.className = "dojo-line-cost";
  cost.textContent = one.price + " ⚡";
  box.append(tag, pic, title, cost);
  return box;
}

/** Окно «Бросить»: дела пропадут, и об этом надо сказать прямо. */
async function dojoAskStop(one) {
  const ok = await confirmAction(
    "Бросить обучение «" + one.title + "»?\n\nСделанные для него дела не " +
      "сохранятся."
  );
  if (!ok) return;
  await dojoAction({ action: "stop", code: one.code });
}

// ---------- АЗС: три колонки на весь город ----------
//
// Заряд тратит дорога, а наливают его только здесь. Экран устроен
// вокруг двух списков: колонки города сверху, свои машины снизу. В
// обе стороны ведёт одно и то же окно мерок — и из колонки выбирают
// машину, и из машины колонку, потому что бойцу бывает удобно и так и
// так: он то приехал заряжать конкретную машину, то увидел свободную
// колонку.

let chargeData = null;
let chargeTimer = null;
// Подпись под дозаряженной машиной. Её же ищут часы, чтобы не
// перерисовывать экран на каждом тике
const CHARGE_DONE = "можно забирать";

async function openCharge() {
  showTab("charge");
}

async function loadCharge() {
  try {
    const response = await fetch("api/charge", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("АЗС не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderCharge(data);
  } catch (error) {
    el("charge-note").textContent = error.message;
  }
}

async function chargeAction(payload) {
  try {
    const data = await post("api/charge", payload);
    haptic((feedback) => feedback.impactOccurred("light"));
    if (data.card) render(data.card, true);
    renderCharge(data);
  } catch (error) {
    popup("АЗС", error.message);
    await loadCharge();
  }
}

function renderCharge(data) {
  chargeData = data;
  el("charge-note").textContent = data.said || data.note || "";
  el("shop-purse-charge").textContent = "";
  el("shop-purse-charge").appendChild(purse(data.credits || 0));

  const body = el("charge-body");
  body.textContent = "";
  body.appendChild(chargeRow(data));
  // Чем платить — наличными или картой: цены на мерках считаются по
  // выбранному кошельку, и переключают его там же, где их видно
  body.appendChild(walletBar(data.purse, loadCharge));
  startChargeClock();
}

/** Три колонки в один ряд — станция и выглядит так. */
function chargeRow(data) {
  const row = document.createElement("div");
  row.className = "charge-row";
  (data.slots || []).forEach((one) => row.appendChild(chargeColumn(one)));
  return row;
}

/** Колонка: сама она, машина под ней и время под машиной.
 *
 * Вся колонка — кнопка: ряд из трёх, и отдельной кнопке под каждой
 * места в нём нет. Что случится от нажатия, написано тут же, под
 * картинкой, — свободна, занята, заряжается или можно забирать.
 */
function chargeColumn(one) {
  const box = document.createElement("button");
  box.type = "button";
  box.className =
    "charge-slot" +
    (one.busy ? " busy" : " free") +
    (one.mine ? " mine" : "") +
    (one.mine && one.ready ? " ready" : "");
  box.dataset.slot = String(one.slot);

  const pic = document.createElement("div");
  pic.className = "charge-pic";
  if (one.image) {
    const img = document.createElement("img");
    img.src = one.image;
    img.alt = one.slot + "-я колонка";
    img.loading = "lazy";
    img.decoding = "async";
    img.addEventListener("error", () => {
      pic.textContent = "🔌";
    });
    pic.appendChild(img);
  } else {
    pic.textContent = "🔌";
  }
  box.appendChild(pic);

  // Машина встаёт под колонкой: пока идёт зарядка — с огоньком, как
  // только налилось — спокойно
  if (one.busy) {
    const car = document.createElement("div");
    car.className = "charge-car" + (one.ready ? " done" : " filling");
    if (one.car_image) {
      const img = document.createElement("img");
      img.src = one.car_image;
      img.alt = one.title;
      img.loading = "lazy";
      img.decoding = "async";
      img.addEventListener("error", () => {
        img.replaceWith(document.createTextNode("🚗"));
      });
      car.appendChild(img);
    } else {
      car.textContent = "🚗";
    }
    const spark = document.createElement("span");
    spark.className = "charge-spark";
    spark.textContent = one.ready ? "✓" : "⚡";
    car.appendChild(spark);
    box.appendChild(car);
  }

  // Время — под машиной, отдельной строкой: его читают чаще всего
  // прочего на этом экране
  const clock = document.createElement("div");
  clock.className = "charge-clock";
  if (one.busy) {
    clock.dataset.until = String(Math.floor(Date.now() / 1000) + one.left);
    clock.textContent = one.ready ? CHARGE_DONE : fullClock(one.left);
  } else {
    clock.textContent = "свободна";
  }
  box.appendChild(clock);

  const who = document.createElement("div");
  who.className = "charge-who";
  who.textContent = one.busy
    ? (one.mine ? "+" + one.percent + "% · твоя" : one.owner)
    : one.slot + "-я колонка";
  box.appendChild(who);

  box.addEventListener("click", () => chargeTap(one));
  return box;
}

/** Нажатие на колонку: поставить, забрать или сказать, что занята. */
function chargeTap(one) {
  if (!one.busy) {
    chargeCarSheet(one.slot);
    return;
  }
  if (!one.mine) {
    popup(
      one.slot + "-я колонка занята",
      "Тут стоит чужая машина — " + one.title + ". Её заберёт хозяин."
    );
    return;
  }
  if (!one.ready) {
    popup(
      one.title,
      "Ещё заряжается: осталось " + fullClock(one.left) +
        ". Зарядка идёт и без тебя — вернись позже."
    );
    return;
  }
  chargeAction({ action: "collect", slot: one.slot });
}

/** Полоска заряда: число числом, а запас — на глаз. */
function chargeBar(percent) {
  const bar = document.createElement("div");
  bar.className = "charge-bar";
  const fill = document.createElement("div");
  fill.className =
    "charge-fill" + (percent <= 25 ? " low" : percent >= 75 ? " high" : "");
  fill.style.width = Math.max(0, Math.min(100, percent)) + "%";
  bar.appendChild(fill);
  return bar;
}

/** Окно выбора машины: картинки в два ряда, как в гараже.
 *
 * Заряжают только то, что при себе: машина, оставленная на парковке
 * дома, в этот список не приходит вовсе — за ней надо сходить.
 */
function chargeCarSheet(slot) {
  const data = chargeData || {};
  const cars = (data.cars || []).filter((one) => one.can_charge);
  openSheet(
    slot + "-я колонка",
    cars.length
      ? "Какую машину ставим?"
      : "Ставить нечего: к колонке подают то, что при себе, и только не " +
        "полную. Машину с парковки дома сюда не подать — за ней надо " +
        "сходить.",
    true
  );
  const list = el("sheet-list");
  const grid = document.createElement("div");
  grid.className = "charge-cars";
  cars.forEach((one) => grid.appendChild(chargeCarTile(one, slot)));
  list.appendChild(grid);
  list.appendChild(
    button("Отменить", { secondary: true, onClick: () => closeSheet() })
  );
}

/** Машина в окне выбора: картинка, имя и заряд. */
function chargeCarTile(one, slot) {
  const box = document.createElement("button");
  box.type = "button";
  box.className = "charge-car-tile";

  const pic = document.createElement("div");
  pic.className = "charge-car-pic";
  if (one.image) {
    const img = document.createElement("img");
    img.src = one.image;
    img.alt = one.title;
    img.loading = "lazy";
    img.decoding = "async";
    img.addEventListener("error", () => {
      pic.textContent = "🚗";
    });
    pic.appendChild(img);
  } else {
    pic.textContent = "🚗";
  }
  box.appendChild(pic);

  const title = document.createElement("div");
  title.className = "charge-car-title";
  title.textContent = one.title;
  box.appendChild(title);

  box.appendChild(chargeBar(one.charge));
  const tag = document.createElement("div");
  tag.className = "charge-car-tag";
  tag.textContent = one.charge + "% · " + one.km_left + " км";
  box.appendChild(tag);

  box.addEventListener("click", () => {
    closeSheet();
    chargeStepSheet(one, slot);
  });
  return box;
}

/** Окно мерок: три квадрата в ряд, выбор и две кнопки внизу.
 *
 * Сколько прольётся мимо бака, написано на самой мерке: платить за
 * пролитое, не зная, что оно прольётся, обидно.
 */
function chargeStepSheet(car, slot) {
  const steps = car.steps || [];
  let picked = steps.length ? steps[0].percent : 0;
  openSheet(
    car.title + " · " + slot + "-я колонка",
    "Заряд " + car.charge + "%. Сверх полного бака заряд пропадает.",
    true
  );
  const list = el("sheet-list");

  const row = document.createElement("div");
  row.className = "charge-steps";
  const tiles = steps.map((step) => {
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "charge-step" + (step.afford ? "" : " poor");
    tile.dataset.percent = String(step.percent);

    const head = document.createElement("div");
    head.className = "charge-step-head";
    head.textContent = "+" + step.percent + "%";
    const price = document.createElement("div");
    price.className = "charge-step-price";
    price.textContent = num(step.price) + " 💰";
    const time = document.createElement("div");
    time.className = "charge-step-time";
    time.textContent = step.time_text;
    tile.append(head, price, time);
    if (step.waste) {
      const spill = document.createElement("div");
      spill.className = "charge-step-waste";
      spill.textContent = "мимо " + step.waste + "%";
      tile.appendChild(spill);
    }

    tile.addEventListener("click", () => {
      if (!step.afford) {
        popup("Не хватает", "Столько кредитов у тебя нет.");
        return;
      }
      picked = step.percent;
      paint();
    });
    row.appendChild(tile);
    return tile;
  });
  list.appendChild(row);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  const go = button("Заряжать", {
    onClick: () => {
      closeSheet();
      chargeAction({
        action: "plug",
        code: car.code,
        slot: slot,
        percent: picked,
      });
    },
  });
  buttons.append(
    go,
    button("Отменить", { secondary: true, onClick: () => closeSheet() })
  );
  list.appendChild(buttons);

  function paint() {
    tiles.forEach((tile) => {
      tile.classList.toggle(
        "picked",
        Number(tile.dataset.percent) === picked
      );
    });
    const step = steps.find((one) => one.percent === picked);
    go.disabled = !step || !step.afford;
  }
  paint();
}

function startChargeClock() {
  stopChargeClock();
  chargeTimer = setInterval(tickCharge, 1000);
  tickCharge();
}

function stopChargeClock() {
  if (chargeTimer) clearInterval(chargeTimer);
  chargeTimer = null;
}

/** Часы под колонками: дошли до нуля — спрашиваем сервер заново.
 *
 * Часы есть только у занятых колонок, по ним и считаем: все три
 * свободны — тикать не над чем, и таймер останавливается сам.
 */
function tickCharge() {
  const clocks = document.querySelectorAll(
    "#charge-body .charge-clock[data-until]"
  );
  if (!clocks.length) {
    stopChargeClock();
    return;
  }
  const now = Math.floor(Date.now() / 1000);
  let ripe = false;
  clocks.forEach((clock) => {
    const left = Math.max(0, Number(clock.dataset.until || 0) - now);
    if (!left) {
      if (clock.textContent !== CHARGE_DONE) ripe = true;
      clock.textContent = CHARGE_DONE;
      return;
    }
    clock.textContent = fullClock(left);
  });
  // Забрать машину разрешает сервер, и узнать об этом можно только у
  // него: дотикали — перерисовываем экран целиком
  if (ripe) loadCharge();
}

// ---------- тюрьма: свой срок и те, кто сидит рядом ----------

let prisonData = null;
let prisonTimer = null;

async function openPrison() {
  showTab("prison");
  await loadPrison();
}

async function loadPrison() {
  try {
    const response = await fetch("api/prison", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Тюрьма не отвечает.");
    const data = await response.json();
    if (data.card) render(data.card, true);
    renderPrison(data);
  } catch (error) {
    el("prison-note").textContent = error.message;
  }
}

function renderPrison(data) {
  prisonData = data;
  el("prison-note").textContent = data.note || "";
  const body = el("prison-body");
  body.textContent = "";

  // Свой срок — первой полкой: сидящему всё остальное пока не важно
  if (data.mine) body.appendChild(myTermBox(data.mine));
  // Залог — сразу под сроком: это единственная дверь отсюда наружу
  if (data.bail && data.bail.price) body.appendChild(bailBox(data.bail));
  body.appendChild(inmatesBox(data));
  startPrisonClock();
}

/** Свой срок: часы идут на странице, а час выхода считает сервер. */
function myTermBox(term) {
  const box = document.createElement("section");
  box.className = "shift";
  const head = document.createElement("div");
  head.className = "shift-head";
  head.textContent = "Ты сидишь";
  const clock = document.createElement("div");
  clock.className = "shift-clock jail-clock";
  clock.dataset.until = String(term.until);
  clock.textContent = "Осталось " + fullClock(term.left);
  box.append(head, clock);

  const note = document.createElement("p");
  note.className = "screen-note";
  // Начало строки приходит с сервера: у судебной отсидки номера нет
  // вовсе — суд считает угоны, а не приводы
  note.textContent =
    term.head + ", срок " + term.hours + " ч. Выйдешь "
    + term.out_text + ". Из тюрьмы не выходят — ждут.";
  box.appendChild(note);
  return box;
}

/** Залог: выйти деньгами. Привод при этом остаётся в деле.
 *
 * Цену считает сервер по ступени лестницы, а не по остатку часов:
 * платят за привод, а не за неудобство. Кнопка гаснет, когда денег не
 * хватает, — но цену видно всегда, иначе копить не на что. */
function bailBox(bail) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "💰 Залог · " + num(bail.price) + " 💰";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = bail.enough
    ? "Внесёшь залог — выйдешь сейчас. Привод остаётся в деле: "
      + "следующий срок будет ступенью выше, и залог дороже."
    : "У тебя " + num(bail.purse) + " 💰 — на залог не хватает.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Внести залог", {
      disabled: !bail.enough,
      onClick: () => prisonAction({ action: "bail" }),
    })
  );
  box.appendChild(buttons);
  return box;
}

let prisonBusy = false;

async function prisonAction(payload) {
  if (prisonBusy) return;
  prisonBusy = true;
  try {
    const data = await post("api/prison", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    renderPrison(data);
    if (data.said) popup("Тюрьма", data.said);
  } catch (error) {
    popup("Тюрьма", error.message);
    await loadPrison();
  } finally {
    prisonBusy = false;
  }
}

/** Кто сидит сейчас: имя, который это раз и сколько осталось. */
function inmatesBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "За решёткой · " + (data.total || 0);
  box.appendChild(head);

  if (!(data.inmates || []).length) {
    const empty = document.createElement("p");
    empty.className = "shelf-empty";
    empty.textContent = "Камеры пусты.";
    box.appendChild(empty);
    return box;
  }

  (data.inmates || []).forEach((one) => {
    const row = document.createElement("article");
    row.className = "neighbour" + (one.mine ? " me" : "");
    const line = document.createElement("header");
    line.className = "neighbour-head";
    const name = document.createElement("span");
    name.className = "neighbour-name";
    name.textContent =
      one.name + (one.level ? " [" + one.level + "]" : "")
      + (one.mine ? " · ты" : "");
    // Часы у каждого свои: час выхода приезжает с сервера, секунды
    // отсчитывает страница — как у сбора в рейд
    const left = document.createElement("span");
    left.className = "neighbour-clan jail-clock";
    left.dataset.until = String(one.until);
    left.textContent = fullClock(one.left);
    line.append(name);
    // Карточка сидящего открывается и за решёткой: уровень у него не
    // пропал, и знать, кого город взял, полезно. Нулевой уровень —
    // бойца в базе уже нет, и значку нечего открывать
    if (one.level) line.appendChild(rivalInfo(one));
    line.appendChild(left);
    row.appendChild(line);

    const note = document.createElement("p");
    note.className = "neighbour-note";
    note.textContent =
      one.head + ", срок " + one.hours + " ч. Выйдет " + one.out_text + ".";
    row.appendChild(note);
    box.appendChild(row);
  });

  const ladder = document.createElement("p");
  ladder.className = "thing-note";
  ladder.textContent =
    "Срок растёт от числа отсидок: " + (data.terms || []).join(", ")
    + " ч, дальше столько же.";
  box.appendChild(ladder);
  return box;
}

function startPrisonClock() {
  stopPrisonClock();
  prisonTimer = setInterval(tickPrison, 1000);
  tickPrison();
}

function stopPrisonClock() {
  if (prisonTimer) clearInterval(prisonTimer);
  prisonTimer = null;
}

function tickPrison() {
  const nodes = document.querySelectorAll("#prison .jail-clock");
  if (!nodes.length) {
    stopPrisonClock();
    return;
  }
  const now = Math.floor(Date.now() / 1000);
  let over = false;
  nodes.forEach((node) => {
    const left = Math.max(0, Number(node.dataset.until || 0) - now);
    if (!left) over = true;
    const head = node.classList.contains("shift-clock") ? "Осталось " : "";
    node.textContent = head + fullClock(left);
  });
  // Чей-то срок вышел — спрашиваем сервер, кто ещё сидит: решать это
  // страница не должна
  if (over) loadPrison();
}

// ---------- кто здесь: соседи по дому и ограбления ----------
//
// Экран один на весь город, и дом у него тот, в котором боец стоит.
// Ответ сервера всегда полный: по нему видно, что рисовать — список
// соседей, идущую драку или её развязку. Опрашиваем часто, пока драка
// идёт, и редко, когда нет: список соседей меняется минутами, а раунд
// кончается секундами.

let crowdData = null;
let crowdTimer = null;
let crowdDraft = { attacks: {}, block: null };
let crowdRound = null;

async function loadCrowd() {
  try {
    const response = await fetch("api/crowd", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("crowd-note").textContent = "Дом не открылся.";
      return;
    }
    renderCrowd(await response.json());
  } catch (error) {
    el("crowd-note").textContent = error.message;
  }
}

async function crowdAction(payload) {
  try {
    const data = await post("api/crowd", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    renderCrowd(data);
    if (data.said) popup("Кто здесь", data.said);
  } catch (error) {
    popup("Кто здесь", error.message);
    await loadCrowd();
  }
}

function crowdPollRate(data) {
  return data && data.fight ? 2000 : 10000;
}

function armCrowdPoll(rate) {
  if (crowdTimer) clearInterval(crowdTimer);
  crowdTimer = setInterval(loadCrowd, rate);
}

function stopCrowdPoll() {
  if (crowdTimer) clearInterval(crowdTimer);
  crowdTimer = null;
}

function renderCrowd(data) {
  crowdData = data;
  // Новый раунд — намётки прошлого сбрасываем: ушедшее судье обратно
  // подсвечивать нечего
  const round = data.fight ? data.fight.id + ":" + data.fight.round : null;
  if (round !== crowdRound) {
    crowdRound = round;
    crowdDraft = { attacks: {}, block: null };
  }
  if (crowdTimer) armCrowdPoll(crowdPollRate(data));

  el("crowd-title").textContent = "👥 " + (data.place_title || "Кто здесь");
  el("shop-purse-crowd").textContent = "";
  el("shop-purse-crowd").appendChild(purse(data.credits || 0));
  el("crowd-note").textContent = data.said || data.note || "";

  const body = el("crowd-body");
  body.textContent = "";

  if (data.result) {
    body.appendChild(robberyBox(data.result));
    return;
  }
  if (data.fight) {
    body.appendChild(robberyBox(data.fight));
    return;
  }
  // Патруль в доме — строкой над соседями: разыскиваемому её читать
  // поздно (его уже взяли), а чистому она говорит, где не стоит
  // задерживаться, если на нём когда-нибудь будет ордер
  if ((data.patrol ?? -1) >= 0) body.appendChild(patrolNote(data));
  (data.fights || []).forEach((one) => body.appendChild(fightRowCard(one)));
  body.appendChild(crowdList(data));
}

/** Плашка «в доме патруль»: двое городских, и они смотрят на ордера. */
function patrolNote(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "🚔 В доме патруль";
  const said = document.createElement("p");
  said.className = "screen-note";
  said.textContent =
    "Двое городских. Разыскиваемого они берут здесь же, без "
    + "предупреждения и без кнопок.";
  box.append(head, said);
  return box;
}

/** Список соседей: кто в сети, чья семья и можно ли взять за карман. */
function crowdList(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "В этом доме";
  box.appendChild(head);
  if (!(data.crowd || []).length) {
    const said = document.createElement("p");
    said.className = "screen-note";
    said.textContent = "Пусто. Ты тут один.";
    box.appendChild(said);
    return box;
  }
  data.crowd.forEach((one) => box.appendChild(neighbourCard(one, data)));
  return box;
}

function neighbourCard(one, data) {
  const box = document.createElement("article");
  box.className = "neighbour" + (one.online ? "" : " away")
    + (one.patrol ? " patrol" : "");

  // Портрета в строке нет ни у кого: в доме стоят и соседи, и
  // городовые, и узнают их одинаково — по имени с уровнем. Лицо у
  // городового было, и из-за него список делился надвое по тому, кто
  // чей, а не по тому, что с человеком в этом доме можно сделать.
  // Лицо осталось в карточке под ℹ️ — там оно есть и у соседа
  const head = document.createElement("header");
  head.className = "neighbour-head";
  const name = document.createElement("span");
  name.className = "neighbour-name";
  // Розыск виден всем, не только значку: город знает, кого ищут
  name.textContent = (one.patrol ? "🚔 " : one.online ? "🟢 " : "⚪️ ")
    + (one.wanted ? "🔎 " : "")
    + one.name + " [" + one.level + "]";
  const where = document.createElement("span");
  where.className = "neighbour-clan";
  where.textContent = one.clan || "";
  // Значок ℹ️ стоит у всякого, кто в доме стоит: и у соседа, и у
  // городового. Кто перед тобой — это первый вопрос и к тому, кого
  // собираешься взять за карман, и к тому, кто пришёл за тобой
  head.append(name, rivalInfo(one), where);
  box.appendChild(head);

  const said = document.createElement("p");
  said.className = "neighbour-note";
  said.textContent = one.online ? "В сети" : one.presence;
  box.appendChild(said);

  if (one.can_arrest) {
    // У значка своя кнопка: задержание не стоит лицензии
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("🚔 Задержать", {
        onClick: () => crowdAction({ action: "arrest", user: one.user_id }),
      })
    );
    box.appendChild(buttons);
  } else if (one.can_rob) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("💰 Ограбить", {
        onClick: () => crowdAction({ action: "rob", user: one.user_id }),
      })
    );
    box.appendChild(buttons);
  } else if (one.why) {
    // Почему нельзя — говорим, а не прячем кнопку молча
    const why = document.createElement("p");
    why.className = "neighbour-why";
    why.textContent = one.why;
    box.appendChild(why);
  }

  // Машина под соседом: её уводят отдельной кнопкой, и в сети он для
  // этого быть не обязан — важно, что он оставил её на себе
  const car = one.car || {};
  if (car.code) {
    const line = document.createElement("p");
    line.className = "neighbour-note";
    line.textContent = "🚗 " + car.title + " · " + car.plate;
    box.appendChild(line);
    if (car.can_steal) {
      const buttons = document.createElement("div");
      buttons.className = "thing-buttons";
      buttons.appendChild(
        button("🔑 Угнать машину", {
          onClick: () => crowdAction({ action: "steal", car: car.id }),
        })
      );
      box.appendChild(buttons);
    } else if (car.why) {
      const why = document.createElement("p");
      why.className = "neighbour-why";
      why.textContent = car.why;
      box.appendChild(why);
    }
  }

  // Угнанное в его руках — для значка. Спящему машину не возвращают
  // дракой: её просто забирают, того, кто в сети, задерживают
  const wanted = one.wanted_car || {};
  if (wanted.id) {
    const line = document.createElement("p");
    line.className = "neighbour-note";
    line.textContent = "🔎 в розыске: " + wanted.title + " · " + wanted.plate;
    box.appendChild(line);
    if (wanted.can_take) {
      const buttons = document.createElement("div");
      buttons.className = "thing-buttons";
      buttons.appendChild(
        button("🚔 Забрать машину", {
          onClick: () => crowdAction({ action: "take", car: wanted.id }),
        })
      );
      box.appendChild(buttons);
    } else {
      const why = document.createElement("p");
      why.className = "neighbour-why";
      why.textContent = "Он в городе — молча машину не забрать. Задерживай.";
      box.appendChild(why);
    }
  }
  return box;
}

/** Идущая в доме драка: кто кого и можно ли вмешаться. */
function fightRowCard(one) {
  const box = document.createElement("article");
  box.className = "neighbour fight";

  const head = document.createElement("header");
  head.className = "neighbour-head";
  const name = document.createElement("span");
  name.className = "neighbour-name";
  name.textContent = (one.kind === "arrest" ? "🚔 " : "⚔️ ")
    + one.attacker + " → " + one.victim;
  const round = document.createElement("span");
  round.className = "neighbour-clan";
  round.textContent = "раунд " + one.round;
  head.append(name, round);
  box.appendChild(head);

  const said = document.createElement("p");
  said.className = "neighbour-note";
  said.textContent = one.sides.red.join(", ") + " — против — "
    + one.sides.blue.join(", ");
  box.appendChild(said);

  if (one.can_step_in) {
    // Полицейский встаёт за того, на кого напали, и без лицензии
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("🚔 Вмешаться", {
        onClick: () => crowdAction({ action: "step_in", raid_id: one.id }),
      })
    );
    box.appendChild(buttons);
  } else if (one.can_join) {
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Вмешаться " + one.side_title, {
        onClick: () => crowdAction({ action: "join", raid_id: one.id }),
      })
    );
    box.appendChild(buttons);
  } else if (one.why) {
    const why = document.createElement("p");
    why.className = "neighbour-why";
    why.textContent = one.why;
    box.appendChild(why);
  }
  return box;
}

/** Драка целиком: заголовок, доска, кнопки хода и журнал. */
function robberyBox(fight) {
  const box = document.createElement("div");
  box.className = "fight-panel";

  // Шапка как в групповом бою: кто на кого и какой раунд. Часы хода
  // тут же: кто не нажал, за того бьёт случай
  const head = document.createElement("p");
  head.className = "fight-round";
  head.textContent = fight.finished
    ? finishedTitle(fight)
    : (fight.kind === "arrest" ? "🚔 " : "⚔️ ")
      + fight.attacker + " → " + fight.victim + " — раунд " + fight.round;
  box.appendChild(head);

  const who = document.createElement("p");
  who.className = "fight-line";
  who.textContent = fight.finished
    ? fight.place_title + " · раундов: " + fight.round
    : fight.place_title
      + (fight.seconds_left ? " · ход " + clockText(fight.seconds_left) : "");
  box.appendChild(who);

  box.appendChild(robberyBoard(fight));
  box.appendChild(robberyFoot(fight));
  // Журнал внизу и всегда: ради него сюда и смотрят, когда свой ход уже
  // сделан, — и после драки он остаётся единственным, что было
  if ((fight.log || []).length) box.appendChild(robberyLog(fight));
  return box;
}

// Своя сторона слева, чужая справа — и так же у того, кто дерётся за
// другую. Смотрящему со стороны слева налётчики: драку начали они
function robberyBoard(fight) {
  const red = fight.red || [];
  const blue = fight.blue || [];
  const you = red.concat(blue).find((one) => one.is_self) || null;
  const ours = you && blue.indexOf(you) >= 0 ? blue : red;
  const theirs = ours === red ? blue : red;
  return brawlBoard(
    ours, theirs, you, fight.foe, Boolean(fight.yours) && !fight.finished
  );
}

function finishedTitle(fight) {
  if (fight.kind === "arrest") {
    return fight.won ? "🚔 Задержан" : "🏃 Ушёл";
  }
  return fight.won ? "💰 Карман взят" : "🛡 Отбились";
}

/** Что под доской: кнопки хода, строка со стороны или «Понятно». */
function robberyFoot(fight) {
  if (fight.finished) {
    const box = document.createElement("div");
    box.className = "fight-finish";
    (fight.summary || []).forEach((line) => {
      const said = document.createElement("p");
      said.className = "log-line";
      said.textContent = line;
      box.appendChild(said);
    });
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Понятно", { onClick: () => crowdAction({ action: "done" }) })
    );
    box.appendChild(buttons);
    return box;
  }
  if (!fight.yours || !fight.alive) {
    const said = document.createElement("p");
    said.className = "fight-line";
    said.textContent = fight.alive
      ? "Ты смотришь со стороны."
      : "Тебя вынесли — досматривай со стороны.";
    return said;
  }
  if (!fight.paired) {
    // Сторона больше другой: кому-то пары в этом раунде не досталось
    const said = document.createElement("p");
    said.className = "fight-line";
    said.textContent = "В этом раунде пары тебе не досталось. Ждём.";
    return said;
  }
  if (fight.acted) {
    // Строки «ход принят» тут нет нарочно: на доске у своей карточки
    // уже стоит галочка, и повторять то же самое словами незачем.
    // Остаются заготовки — по ним видно, что накоплено к размену
    return restingTricks(fight);
  }
  return robberyTurnForm(fight);
}

function robberyTurnForm(fight) {
  const box = document.createElement("div");
  box.className = "turn-form";
  const hands = fight.hands && fight.hands.length
    ? fight.hands
    : [{ hand: 0, icon: "👊", title: "Кулаки" }];

  if (fight.foe && fight.foe.alive) {
    const aim = document.createElement("p");
    aim.className = "raid-aim";
    aim.textContent = "Бьём: " + fight.foe.name
      + " [" + fight.foe.hp + "/" + fight.foe.max_hp + "]";
    box.appendChild(aim);
  }

  const tricks = abilityPanel(fight.abilities, (trick) =>
    useAbility("api/crowd", trick, renderCrowd)
  );
  if (tricks) box.appendChild(tricks);

  box.appendChild(
    zoneColumns(
      hands,
      fight.attacks,
      fight.blocks,
      () => crowdDraft,
      "crowd",
      paintCrowdDraft
    )
  );

  const go = document.createElement("button");
  go.type = "button";
  go.id = "crowd-go";
  go.className = "btn neon wide";
  go.textContent = "Вперёд!";
  go.disabled = !crowdReady(hands);
  go.addEventListener("click", () => {
    const move = {
      action: "turn",
      attacks: crowdDraft.attacks,
      block: crowdDraft.block,
    };
    crowdDraft = { attacks: {}, block: null };
    crowdAction(move);
  });
  box.appendChild(go);
  return box;
}

function crowdReady(hands) {
  return Boolean(crowdDraft.block)
    && hands.every((row) => crowdDraft.attacks[row.hand]);
}

function paintCrowdDraft() {
  const go = el("crowd-go");
  if (!go || !crowdData || !crowdData.fight) return;
  const hands = crowdData.fight.hands && crowdData.fight.hands.length
    ? crowdData.fight.hands
    : [{ hand: 0 }];
  go.disabled = !crowdReady(hands);
}

/** Журнал драки словами судьи — тот же, что в рейде и на штурме. */
function robberyLog(fight) {
  const box = document.createElement("div");
  box.className = "fight-log";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Ход драки";
  box.appendChild(head);
  fight.log.slice().reverse().forEach((turn) => judgeLines(turn, box, true));
  return box;
}

// Счётчик соседей в углу карты. Город большой, и это единственное
// место, откуда видно, что рядом кто-то есть
function paintCrowdChip() {
  const chip = el("map-crowd");
  const here = (mapData && mapData.crowd) || { total: 0, online: 0, fights: 0 };
  const going = Boolean(mapData && mapData.road && mapData.road.going);
  const shown = Boolean(here.total || here.fights) && !going;
  chip.classList.toggle("hidden", !shown);
  if (!shown) return;
  chip.textContent = here.fights
    ? "⚔️ " + here.fights + " · 👥 " + here.online
    : "👥 " + here.online + " из " + here.total;
  chip.classList.toggle("hot", Boolean(here.fights));
}

// Машины у этого здания — второй значок в том же углу. Оставленная
// машина стоит на улице, и видит её всякий, кто сюда пришёл
function paintCarsChip() {
  const chip = el("map-cars");
  if (!chip) return;
  const cars = carsHere();
  const going = Boolean(mapData && mapData.road && mapData.road.going);
  const shown = Boolean(cars.length) && !going;
  chip.classList.toggle("hidden", !shown);
  if (!shown) return;
  chip.textContent = "🚗 " + cars.length;
  chip.classList.toggle("hot", cars.some((one) => one.wanted));
}

function carsHere() {
  return (mapData && mapData.cars) || [];
}

// ---------- машины у здания: список и кнопки ----------
//
// Оставленная машина стоит на улице, и улица — это карта. Поэтому в
// ключах её нет вовсе: в ключах то, что при бойце. Нажал на значок —
// открылся список того, что стоит у этого крыльца, и кнопки там же.
// Своё забирают, чужое уводят, разыскиваемое увозит патруль.

function carsHereSheet() {
  const cars = carsHere();
  openSheet(
    "🚗 У этого здания",
    cars.length
      ? "Стоят на улице: видит их каждый, кто сюда пришёл."
      : "Тут пусто: у этого здания никто машину не оставлял.",
    true
  );
  const list = el("sheet-list");
  // Рамка и кнопки под ней — разные вещи: в рамке машина, под ней то,
  // что с ней можно сделать. Кнопки «Закрыть» тут нет вовсе: у всплывашки
  // свой крест в шапке, а внизу списка она читалась как кнопка последней
  // машины — и давила на ту же рамку, что и «Угнать»
  cars.forEach((one) => {
    list.appendChild(hereCard(one));
    list.appendChild(hereButtons(one));
  });
}

// Кнопка в этом списке ходит в ту же ручку ключей, а показывает итог
// карта: машина стоит на улице, и свежая правда о ней лежит там
async function hereAction(payload) {
  try {
    const data = await post("api/keys", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    renderKeys(data.keys || [], data.limit || 0);
    await loadMap();
    if (carsHere().length) carsHereSheet();
    else closeSheet();
    if (data.said) popup("Машина", data.said);
  } catch (error) {
    popup("Машина", error.message);
    await loadMap();
    if (carsHere().length) carsHereSheet();
    else closeSheet();
  }
}

/** Что стоит у этого здания: название, сама машина и чья она.

    Машину показываем картинкой, а не одним названием: у здания их
    может стоять несколько, и отличать «Бронированный внедорожник» от
    «Неонового купе» по строке — работа, которой быть не должно. */
function hereCard(one) {
  const box = document.createElement("article");
  box.className = "thing car-here";
  const head = document.createElement("h3");
  head.className = "thing-title";
  head.textContent = one.title + " · " + one.plate;
  box.appendChild(head);

  const pic = document.createElement("div");
  pic.className = "car-here-pic";
  pic.appendChild(
    slotPicture({ image: one.image, title: one.title, icon: "🚗" }, "🚗")
  );
  box.appendChild(pic);

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = [
    one.mine ? "Твоя" : "Хозяин: " + one.owner,
    one.impound ? "изъята, в участке" : "",
    one.wanted ? "в розыске" : "",
  ].filter(Boolean).join(" · ");
  box.appendChild(said);

  if (!one.mine && !one.can_steal && one.why) {
    const why = document.createElement("p");
    why.className = "thing-note";
    why.textContent = one.why;
    box.appendChild(why);
  }
  return box;
}

/** Что с этой машиной можно сделать — рядом кнопок под её рамкой. */
function hereButtons(one) {
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons car-here-acts";
  if (one.mine && !one.impound) {
    buttons.appendChild(
      button("Забрать", {
        onClick: () => hereAction({ action: "pick", car: one.id }),
      })
    );
  }
  // Улица — не стоянка: брошенную уводят отсюда же, и мафии для этого
  // не нужен ни бой, ни спящий хозяин
  if (one.can_steal) {
    buttons.appendChild(
      button("🔑 Угнать", {
        onClick: () => hereAction({ action: "steal", car: one.id }),
      })
    );
  }
  // Патрулю — увезти разыскиваемую в участок: хозяин заберёт её там
  if (one.can_deliver) {
    buttons.appendChild(
      button("🚔 В участок", {
        onClick: () => hereAction({ action: "deliver", car: one.id }),
      })
    );
  }
  return buttons;
}

// ---------- война за территории ----------
//
// Один экран на всю войну, и что рисовать — решает не страница, а
// сервер: ответ всегда полный, и по нему видно, идёт ли сбор, волна
// или всё уже кончилось. Опрос как у рейда: пока что-то живое — две
// секунды, пусто — десять.

// Откуда зашли в войну: из особняка, из участка или с карты. Туда же
// и вернёт кнопка «назад» — иначе из территорий приходится выходить на
// карту и заново входить в дом, из которого пришёл
let turfFrom = "map";
const TURF_BACKS = {
  mafia: "← В особняк", police: "← В участок", map: "← На карту",
};

function openTurf(from) {
  turfFrom = TURF_BACKS[from] ? from : "map";
  el("turf-back").textContent = TURF_BACKS[turfFrom];
  showTab("turf");
}

let turfData = null;
let turfTimer = null;
let turfDraft = { attacks: {}, block: null };
let turfWave = null;

async function loadTurf() {
  try {
    const response = await fetch("api/turf", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("turf-note").textContent = "Карта войны не открылась.";
      return;
    }
    renderTurf(await response.json());
  } catch (error) {
    el("turf-note").textContent = error.message;
  }
}

async function turfAction(payload) {
  try {
    const data = await post("api/turf", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    // Без окна поверх боя: сказанное встаёт строкой под заголовком, как
    // в групповом бою. Окно посреди волны закрывает собой доску — и
    // закрывает её в тот самый миг, когда на неё и смотрят
    renderTurf(data);
  } catch (error) {
    popup("Территории", error.message);
    await loadTurf();
  }
}

/** Как часто опрашивать: идёт сбор или бой — часто, иначе редко. */
function turfPollRate(data) {
  return data && (data.muster || data.siege) ? 2000 : 10000;
}

function armTurfPoll(rate) {
  if (turfTimer) clearInterval(turfTimer);
  turfTimer = setInterval(loadTurf, rate);
}

function stopTurfPoll() {
  if (turfTimer) clearInterval(turfTimer);
  turfTimer = null;
}

function renderTurf(data) {
  turfData = data;
  // Новая волна — намётки прошлой сбрасываем: то, что ушло судье,
  // обратно подсвечивать нечего
  const wave = data.siege ? data.siege.id + ":" + data.siege.wave : null;
  if (wave !== turfWave) {
    turfWave = wave;
    turfDraft = { attacks: {}, block: null };
  }
  if (turfTimer) armTurfPoll(turfPollRate(data));

  el("shop-purse-turf").textContent = "";
  el("shop-purse-turf").appendChild(purse(data.credits || 0));
  el("turf-note").textContent = data.said || data.note || "";

  const body = el("turf-body");
  body.textContent = "";

  // Итог закрывают сами: пока его не прочли, он висит поверх всего.
  // Панель у идущего штурма и у итога одна: разница только в том, что
  // внизу — кнопки хода или «Понятно», а журнал нужен и там, и там
  if (data.result) {
    body.appendChild(siegeBox(data.result));
    // Взял точку — её надо держать: без выставленного она не платит. Тот,
    // кто вёл отряд, стоит ногами ровно на ней, и прилавок ему тут же:
    // иначе про охрану узнают через сутки, по пустой казне
    if (data.result.won && data.hire && data.hire.side) {
      body.appendChild(hireBox(data));
    }
    return;
  }
  if (data.siege) {
    body.appendChild(siegeBox(data.siege));
    return;
  }
  if (data.muster) body.appendChild(musterBox(data.muster));
  // Точка под ногами — первым делом: с её кнопки сюда и пришли, и
  // первое, что надо увидеть, — кто на ней стоит
  if (data.here_spot) body.appendChild(spotPanel(data.here_spot));
  body.appendChild(turfTallyBox(data));
  if (data.hire && data.hire.side) body.appendChild(hireBox(data));
  // Точка под ногами идёт первой: остальной список — сводка по доходу,
  // а кнопка сбора бывает только у неё, и искать её внизу незачем
  const spots = (data.spots || []).slice().sort(
    (a, b) => Number(b.here) - Number(a.here)
  );
  spots.forEach((one) => body.appendChild(spotCard(one, data)));
}

/** Свои дела: сколько точек, сколько приносят и что в казне. */
function turfTallyBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = data.side && data.side.title
    ? "За кого воюешь: " + data.side.title
    : "Ты воюешь сам за себя";
  box.appendChild(head);
  box.appendChild(
    paperRows([
      ["Точек", data.held + " из " + data.ceiling],
      ["Доход", data.income ? num(data.income) + " 💰 в сутки" : "пока ничего"],
      ["В казне", num(data.vault || 0) + " 💰"],
    ])
  );
  return box;
}

/** Строка точки на карте войны. */
function spotCard(one, data) {
  const box = document.createElement("article");
  box.className = "spot" + (one.mine ? " mine" : "") + (one.here ? " here" : "");

  const head = document.createElement("header");
  head.className = "spot-head";
  const title = document.createElement("h3");
  title.className = "spot-title";
  // Отметка впереди имени: по ней чья точка видно, не читая строки ниже
  title.textContent = (one.mark || "") + " " + one.title
    + (one.here ? " · ты здесь" : "");
  const income = document.createElement("span");
  income.className = "spot-income";
  income.textContent = num(one.income) + " 💰/сут";
  head.append(title, income);
  box.appendChild(head);

  const who = document.createElement("p");
  who.className = "spot-owner";
  // Нанятых считаем, городскую охрану называем: её не ставят и не
  // считают, она просто есть на всякой точке, где не хозяйничает семья.
  // Брошенная точка не платит, и об этом говорим прямо: деньги — не
  // за флажок на карте, а за то, что её кто-то держит
  const kept = one.posted
    ? "охрана: " + one.posted + " из " + one.max_posted
    : one.owner.nobody
      ? "городская охрана"
      : "без охраны — не платит";
  who.textContent = (one.mine ? "✅ Держите вы" : "Держит: " + one.owner.title)
    + " · " + kept;
  box.appendChild(who);

  if (one.note) {
    const note = document.createElement("p");
    note.className = "spot-note";
    note.textContent = one.note;
    box.appendChild(note);
  }

  // Точка, на которой не дерутся: воевать не за что, а охрану
  // поставить — надо, и без этой кнопки прилавок остаётся незамеченным
  if (one.action === "guard") {
    if (one.here && data.hire && data.hire.side) {
      const buttons = document.createElement("div");
      buttons.className = "thing-buttons";
      buttons.appendChild(
        button("🛡 Охрана", {
          disabled: !(data.hire || {}).can_post,
          hint: (data.hire || {}).why || "Охрану ставят на своей точке.",
          onClick: showHireShelf,
        })
      );
      box.appendChild(buttons);
    }
    return box;
  }

  // Почему нельзя — говорим, а не прячем кнопку
  if (one.busy) {
    box.appendChild(spotState("За точку уже дерутся."));
    return box;
  }
  if (data.side && data.side.nobody) {
    box.appendChild(spotState("Воевать за территории тебе пока не за кого."));
    return box;
  }
  // Отсюда только смотрят. Отряд собирают у самого дома, и это не
  // придирка интерфейса: так же думает и сервер
  if (!one.here) {
    box.appendChild(spotState("Захват берут на месте: дойди до дома."));
    return box;
  }
  if (!one.can_storm) {
    box.appendChild(spotState("Отсюда на эту точку не ходят."));
    return box;
  }
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (one.action === "free") {
    buttons.appendChild(
      button("🚔 " + one.action_title, {
        onClick: () => turfAction({ action: "free", spot: one.code }),
      })
    );
    box.appendChild(buttons);
    return box;
  }
  buttons.appendChild(
    button((one.action === "arrest" ? "🚔 " : "🚩 ") + one.action_title, {
      disabled: Boolean(data.muster),
      hint: "Ты уже собираешь отряд.",
      onClick: () => turfAction({ action: "call", spot: one.code }),
    })
  );
  box.appendChild(buttons);
  return box;
}

// Прилавок стоит выше списка точек, и после захвата до него не
// доходят — кнопка у точки просто подводит к нему
function showHireShelf() {
  const shelf = el("turf-hire");
  if (shelf && shelf.scrollIntoView) {
    shelf.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

/** Точка под ногами: кто её держит и кто на ней стоит.

    «Охрана: 1 из 10» в списке — число, а не ответ: кого поставили,
    чей он и сколько там городской охраны, по нему не видно. А решать,
    ставить ли ещё одного, надо именно по этому. */
function spotPanel(spot) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  if (spot.badge) {
    const badge = picture(spot.badge, spot.owner.title, "");
    badge.className = "band-badge";
    head.appendChild(badge);
    head.appendChild(document.createTextNode(" " + spot.title));
  } else {
    head.textContent = spot.mark + " " + spot.title;
  }
  box.appendChild(head);

  const rows = [
    ["Держит", spot.mine ? "ваши" : spot.owner.title],
    ["Доход", num(spot.income) + " 💰 в сутки"],
    [
      "Охрана",
      spot.posted.length + " из " + spot.max_posted
        + (spot.guards ? " · городская охрана: " + spot.guards : ""),
    ],
    // Деньги идут за то, что точку держат, а не за флажок на карте
    ["Платит", spot.guarded ? "да" : "нет — на ней никого"],
  ];
  box.appendChild(paperRows(rows));

  (spot.posted || []).forEach((one) => box.appendChild(postedRow(one)));
  if (spot.guards) box.appendChild(guardRow(spot));
  const deed = spotDeed(spot);
  if (deed) box.appendChild(deed);
  return box;
}

/** Кнопка дела под точкой: захват, задержание или охрана.

    Слово на кнопке — то же, что на плашке у дома: семья захватывает,
    город задерживает, а на своей точке и те и другие ставят охрану.
    Кнопка не прячется, когда нажать её нельзя, — гаснет и говорит
    почему: пустое место не объясняет ничего. */
function spotDeed(spot) {
  const hire = (turfData && turfData.hire) || {};
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (spot.action === "guard") {
    buttons.appendChild(
      button("🛡 " + spot.action_title, {
        disabled: !hire.can_post,
        hint: hire.why || "Охрану ставят на своей точке.",
        onClick: showHireShelf,
      })
    );
    return buttons;
  }
  if (spot.action === "free") {
    // Освобождение идёт без боя: драться на пустом доме не с кем
    buttons.appendChild(
      button("🚔 " + spot.action_title, {
        disabled: !spot.can_free,
        hint: "Освобождают на месте.",
        onClick: () => turfAction({ action: "free", spot: spot.code }),
      })
    );
    return buttons;
  }
  if (!spot.action) return null;
  const mark = spot.action === "arrest" ? "🚔 " : "🚩 ";
  buttons.appendChild(
    button(mark + spot.action_title, {
      disabled: !spot.can_storm || Boolean(turfData && turfData.muster),
      hint: spotWhyNot(spot),
      onClick: () => turfAction({ action: "call", spot: spot.code }),
    })
  );
  return buttons;
}

/** Почему кнопку дела нажать нельзя. Одна причина — настоящая.

    Гасить кнопку и объяснять её не тем — хуже, чем спрятать: боец
    уходит с готовым, но ложным ответом. Порядок тот же, что у
    сервера: чужая драка, свой сбор. */
function spotWhyNot(spot) {
  if (spot.busy) return "За точку уже дерутся. Подожди.";
  if (turfData && turfData.muster) return "Ты уже собираешь отряд.";
  return "Сюда с отрядом не ходят.";
}

/** Строка выставленного: лицо, ступень и от кого он тут стоит. */
function postedRow(one) {
  const row = document.createElement("article");
  row.className = "neighbour";
  const line = document.createElement("header");
  line.className = "neighbour-head";
  const name = document.createElement("span");
  name.className = "neighbour-name";
  if (one.picture) {
    const face = picture(one.picture, one.title, "");
    face.className = "npc-face";
    name.appendChild(face);
  }
  name.appendChild(document.createTextNode(
    " " + one.fclass + " " + one.title + " [" + one.level + "]"
  ));
  const from = document.createElement("span");
  from.className = "neighbour-clan";
  from.textContent = "от " + one.owner;
  line.append(name, from);
  row.appendChild(line);
  return row;
}

/** Городская охрана: её не ставят и не считают — она просто есть. */
function guardRow(spot) {
  const row = document.createElement("article");
  row.className = "neighbour away";
  const line = document.createElement("header");
  line.className = "neighbour-head";
  const name = document.createElement("span");
  name.className = "neighbour-name";
  if (spot.guard_picture) {
    const face = picture(spot.guard_picture, "Городская охрана", "");
    face.className = "npc-face";
    name.appendChild(face);
  }
  name.appendChild(document.createTextNode(
    " Городская охрана · " + spot.guards + " × " + spot.guard_level + " ур."
  ));
  const from = document.createElement("span");
  from.className = "neighbour-clan";
  from.textContent = "город";
  line.append(name, from);
  row.appendChild(line);
  return row;
}

/** Охрана точки: кто из отряда её держит и кого сюда поставить.

 * Прилавка здесь больше нет. Охрану не покупают — на точку ставят
 * своего бойца, нанятого в школе: со своими характеристиками, своим
 * оружием и своей бронёй. Поэтому вместо товара здесь отряд, и у
 * каждого видно, свободен он, занят другой точкой или лежит.
 */
function hireBox(data) {
  const hire = data.hire;
  const box = document.createElement("section");
  box.className = "shelf";
  box.id = "turf-hire";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Охрана точки";
  box.appendChild(head);

  // Зачем это вообще. Список сам по себе ничего не объясняет, а
  // стоящему на своей пустой точке надо сказать прямо: доход идёт за
  // то, что её держат, а не за флажок на карте
  if (hire.can_post) {
    const call = document.createElement("p");
    call.className = "thing-note hire-call";
    call.textContent =
      "🛡 " + hire.spot_title + " за вами. Поставь сюда бойца: без охраны"
      + " точка не платит.";
    box.appendChild(call);
  }

  if (!hire.squad) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent =
      "Отряда пока нет. Бойцов нанимают в Школе боевых искусств — там же,"
      + " где учат приёмам.";
    box.appendChild(empty);
    return box;
  }

  hire.mine.forEach((one) => {
    const row = document.createElement("article");
    row.className =
      "neighbour" + (one.spot || one.hurt ? " away" : "");
    const line = document.createElement("header");
    line.className = "neighbour-head";
    const name = document.createElement("span");
    name.className = "neighbour-name";
    if (one.picture) {
      const face = picture(one.picture, one.title, one.fclass || "");
      face.className = "npc-face";
      name.appendChild(face);
    }
    name.appendChild(
      document.createTextNode(
        " " + one.title + " [" + one.level + "] " + starMark(one.stars)
      )
    );
    const where = document.createElement("span");
    where.className = "neighbour-clan";
    // Трижды разное состояние — трижды разные слова: «в резерве» про
    // лежачего было бы неправдой, а по ней игрок жмёт кнопку
    where.textContent = one.hurt
      ? "в больнице"
      : one.spot === hire.spot
        ? "здесь"
        : one.spot
          ? "на другой точке"
          : "свободен";
    line.append(name, where);
    row.appendChild(line);

    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    if (one.spot === hire.spot && hire.spot) {
      buttons.appendChild(
        button("Снять с точки", {
          secondary: true,
          onClick: () => turfAction({ action: "recall", npc: one.id }),
        })
      );
    } else if (!one.hurt && hire.can_post) {
      buttons.appendChild(
        button("Поставить здесь", {
          neon: true,
          onClick: () => turfAction({ action: "post", npc: one.id }),
        })
      );
    }
    if (buttons.childElementCount) row.appendChild(buttons);
    box.appendChild(row);
  });

  if (hire.why) {
    const why = document.createElement("p");
    why.className = "thing-note";
    why.textContent = hire.why;
    box.appendChild(why);
  }
  return box;
}

function spotState(text) {
  const said = document.createElement("p");
  said.className = "spot-state";
  said.textContent = text;
  return said;
}

/** Сбор отряда: кто записан и сколько ждать. */
function musterBox(muster) {
  const box = document.createElement("section");
  box.className = "shelf muster";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Отряд на " + muster.spot_title;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    "В отряде " + muster.total + " из " + muster.max
    + ". Сбор разойдётся через " + clockText(muster.seconds_left) + ".";
  box.appendChild(note);

  const list = document.createElement("div");
  list.className = "muster-list";
  muster.members.forEach((one) => {
    const row = document.createElement("div");
    row.className = "muster-row" + (one.is_self ? " me" : "");
    row.textContent =
      (one.user_id === muster.leader ? "★ " : "") + one.name;
    list.appendChild(row);
  });
  box.appendChild(list);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (muster.is_leader) {
    buttons.appendChild(
      button("Пошли", { onClick: () => turfAction({ action: "march" }) })
    );
  }
  buttons.appendChild(
    button(muster.is_leader ? "Распустить" : "Выйти", {
      secondary: true,
      onClick: () => turfAction({ action: "leave" }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Штурм целиком: заголовок, стороны, кнопки хода и журнал боя. */
function siegeBox(siege) {
  const box = document.createElement("div");
  box.className = "fight-panel";

  // Шапка как в групповом бою: строка про волну и строка про место.
  // Часы хода тут же: кто не нажал, за того бьёт случай
  const head = document.createElement("p");
  head.className = "fight-round";
  head.textContent = siege.finished
    ? (siege.won ? "🚩 Точка взята" : "🛡 Точка отбита")
    : "🚩 " + siege.spot_title + " — волна " + siege.wave;
  box.appendChild(head);

  const who = document.createElement("p");
  who.className = "fight-line";
  who.textContent = siege.finished
    ? siege.spot_title + " · волн: " + siege.wave
    : "Держит: " + siege.defender
      + (siege.seconds_left ? " · ход " + clockText(siege.seconds_left) : "");
  box.appendChild(who);

  box.appendChild(siegeBoard(siege));
  box.appendChild(siegeFoot(siege));
  // Журнал внизу и всегда: ради него сюда и смотрят, когда свой ход уже
  // сделан, — и после боя он остаётся единственным, что было
  if ((siege.log || []).length) box.appendChild(siegeLog(siege));
  return box;
}

// Доска боя отрядами — одна на штурм и на ограбление, и та же, что в
// групповом бою: внизу ты и тот, кого бьёшь в этом размене, выше
// остальные — свои слева, чужие справа. Шкалы двумя столбиками
// читались хуже: в них не видно, кто с кем сошёлся.
function brawlBoard(ours, theirs, you, foe, mine) {
  const box = document.createElement("div");
  box.className = "raid-board";
  box.appendChild(
    deckOf(
      "raid-mates",
      brawlCards(ours.filter((one) => one !== you), "mate", mine),
      you ? brawlCard(you, "raid-you", mine) : null
    )
  );
  const swords = document.createElement("p");
  swords.className = "versus";
  swords.textContent = "⚔️";
  box.appendChild(swords);
  box.appendChild(
    deckOf(
      "raid-foes",
      brawlCards(
        theirs.filter((one) => !foe || one.user_id !== foe.user_id),
        "foe", false
      ),
      foe ? brawlCard(foe, "boss-card mine", false) : noRivalCard()
    )
  );
  return box;
}

// Отряд слева, гарнизон справа — галочки только у отряда, и только
// пока бой идёт: в итоге «ход сделан» уже ничего не значит
function siegeBoard(siege) {
  const party = siege.party || [];
  const you = party.find((one) => one.is_self) || party[0] || null;
  return brawlBoard(
    party, siege.wall || [], you, siege.foe, !siege.finished
  );
}

// Карты стопки: живые сверху, павшие глубже — как в рейде и в бою
function brawlCards(rows, kind, ours) {
  return byTheLiving(rows).map((one) => {
    const card = stackCard(kind, one.alive);
    stackHead(
      card,
      brawlMark(one, ours) + brawlName(one),
      one.alive ? one.hp + "/" + one.max_hp : "выбыл"
    );
    brawlFace(card.querySelector(".fight-name"), one);
    card.appendChild(fightBar(one));
    return card;
  });
}

// Лицо нанятого или охранника — кружком перед именем. У игрока его нет:
// его карточка и так рядом, а место в строке одно
function brawlFace(into, one) {
  if (!into || !one.picture) return;
  const face = picture(one.picture, one.name, "");
  face.className = "npc-face";
  into.insertBefore(face, into.firstChild);
}

// Крупная карта: имя с уровнем, запас числом и шкала под ними
function brawlCard(one, kind, ours) {
  const box = document.createElement("div");
  box.className = kind + (one.alive ? "" : " down dropped");
  const name = document.createElement("p");
  name.className = "fight-name";
  name.textContent = brawlMark(one, ours) + brawlName(one)
    + " [" + one.level + "]" + (one.is_self ? " — ты" : "");
  brawlFace(name, one);
  const hp = document.createElement("p");
  hp.className = "fight-hp";
  hp.textContent = one.alive ? one.hp + "/" + one.max_hp : "выбыл";
  box.append(name, hp, fightBar(one));
  return box;
}

// Галочку и часы ставим только своим: чужая сторона ведёт свой бросок,
// и «ждём его хода» про неё было бы неправдой
function brawlMark(one, ours) {
  if (!one.alive) return "💀 ";
  if (!ours) return "";
  return one.acted ? "✅ " : "⏳ ";
}

function brawlName(one) {
  return (one.fclass || "") + " " + one.name;
}

/** Что под доской: кнопки хода, строка со стороны или «Понятно». */
function siegeFoot(siege) {
  if (siege.finished) {
    const box = document.createElement("div");
    box.className = "fight-finish";
    (siege.summary || []).forEach((line) => {
      const said = document.createElement("p");
      said.className = "log-line";
      said.textContent = line;
      box.appendChild(said);
    });
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Понятно", { onClick: () => turfAction({ action: "done" }) })
    );
    box.appendChild(buttons);
    return box;
  }
  if (!siege.yours || !siege.alive) {
    const said = document.createElement("p");
    said.className = "fight-line";
    said.textContent = siege.alive
      ? "Ты смотришь со стороны."
      : "Тебя вынесли — отряд дерётся дальше.";
    return said;
  }
  if (siege.acted) {
    // Строки «ход принят» тут нет нарочно: на доске у своей карточки
    // уже стоит галочка, и повторять то же самое словами незачем.
    // Остаются заготовки — по ним видно, что накоплено к размену
    return restingTricks(siege);
  }
  return siegeTurnForm(siege);
}

/** Журнал штурма словами судьи — тот же, что в рейде и в дуэли. */
function siegeLog(siege) {
  const box = document.createElement("div");
  box.className = "fight-log";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Ход штурма";
  box.appendChild(head);
  // Свежее сверху — и между разменами, и внутри размена: в волне на
  // десять бойцов иначе не понять, что было позже
  siege.log.slice().reverse().forEach((turn) => judgeLines(turn, box, true));
  return box;
}

/** Кнопки хода: прицел, приёмы, удар и блок. */
function siegeTurnForm(siege) {
  const box = document.createElement("div");
  box.className = "turn-form";
  const hands = siege.hands && siege.hands.length
    ? siege.hands
    : [{ hand: 0, icon: "👊", title: "Кулаки" }];

  if (siege.foe && siege.foe.alive) {
    const aim = document.createElement("p");
    aim.className = "raid-aim";
    aim.textContent = "Бьём: " + siege.foe.name
      + " [" + siege.foe.hp + "/" + siege.foe.max_hp + "]";
    box.appendChild(aim);
  }

  const tricks = abilityPanel(siege.abilities, (trick) =>
    useAbility("api/turf", trick, renderTurf)
  );
  if (tricks) box.appendChild(tricks);

  box.appendChild(
    zoneColumns(
      hands,
      siege.attacks,
      siege.blocks,
      () => turfDraft,
      "turf",
      paintTurfDraft
    )
  );

  const go = document.createElement("button");
  go.type = "button";
  go.id = "turf-go";
  go.className = "btn neon wide";
  go.textContent = "Вперёд!";
  go.disabled = !turfReady(hands);
  go.addEventListener("click", () => {
    const move = {
      action: "turn",
      attacks: turfDraft.attacks,
      block: turfDraft.block,
    };
    turfDraft = { attacks: {}, block: null };
    turfAction(move);
  });
  box.appendChild(go);
  return box;
}

function turfReady(hands) {
  return Boolean(turfDraft.block)
    && hands.every((row) => turfDraft.attacks[row.hand]);
}

function paintTurfDraft() {
  const go = el("turf-go");
  if (!go || !turfData || !turfData.siege) return;
  const hands = turfData.siege.hands && turfData.siege.hands.length
    ? turfData.siege.hands
    : [{ hand: 0 }];
  go.disabled = !turfReady(hands);
}

// ---------- учёба: приёмная, занятие и выпускной билет ----------
//
// Экран один на пять домов. Что он покажет, решает не страница, а
// сервер: `courses` — что читают здесь, `study` — на чём стоит боец,
// `lesson` — идёт ли занятие прямо сейчас. Любой из трёх бывает пустым,
// и пустой означает ровно одно — этого тут нет.

let studyData = null;
let studyBusy = false;
let studyTimer = null;
// Открытый билет: вопросы с сервера и то, что боец уже выбрал. Верных
// ответов здесь нет — их знает только сервер
let studyExam = null;

async function loadStudy() {
  try {
    const response = await fetch("api/study", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("study-note").textContent = "Сюда не попасть.";
      return;
    }
    renderStudy(await response.json());
  } catch (error) {
    el("study-note").textContent = error.message;
  }
}

async function studyAction(payload) {
  if (studyBusy) return;
  studyBusy = true;
  try {
    const response = await fetch("api/study", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Учёба", data.error || "Не получилось.");
      await loadStudy();
      return;
    }
    haptic((feedback) => feedback.notificationOccurred("success"));
    if (data.card) render(data.card, true);
    // Билет приехал — раскладываем его и держим до ответа. Пришёл
    // результат — билет убираем: попытка кончилась
    if (data.exam) {
      studyExam = {
        course: data.exam.course,
        title: data.exam.title,
        subject: data.exam.subject,
        need: data.exam.pass_mark,
        questions: data.exam.questions,
        chosen: [],
      };
    } else if (data.attempt) {
      studyExam = null;
    }
    renderStudy(data);
    if (data.said) popup("Учёба", data.said);
  } catch (error) {
    popup("Учёба", "Сервер не ответил.");
  } finally {
    studyBusy = false;
  }
}

function renderStudy(data) {
  studyData = data;
  el("study-title").textContent = "🎓 " + (data.title || "Учёба");
  el("shop-purse-study").textContent = "";
  el("shop-purse-study").appendChild(purse(data.credits || 0));
  el("study-note").textContent = data.said || data.note || "";

  const body = el("study-body");
  body.textContent = "";

  // Занятие идёт — всё остальное подождёт: боец заперт на два часа, и
  // показывать ему приёмную с кнопками бессмысленно
  if (data.lesson && data.lesson.seconds_left) {
    body.appendChild(lessonBox(data));
    startStudyClock();
    return;
  }
  stopStudyClock();

  if (studyExam) {
    body.appendChild(studyExamBox());
    return;
  }
  if (data.study && data.study.code) body.appendChild(myCourseBox(data.study));
  (data.courses || []).forEach((one) => body.appendChild(courseCard(one, data)));
  // Чем платить за курс — выбирают здесь же, как в лавке и в автошколе:
  // жалованье приходит на счёт, а кошелёк по умолчанию наличный, и без
  // этого выбора боец с деньгами на карте читал «не хватает кредитов»
  if (!(data.study && data.study.code) && (data.courses || []).length) {
    body.appendChild(walletBar(data.purse, loadStudy));
  }
}

/** Строка приёмной: курс, цена, срок и кнопка записи. */
function courseCard(one, data) {
  const box = document.createElement("article");
  box.className = "course" + (one.done ? " done" : "");

  const head = document.createElement("header");
  head.className = "course-head";
  const title = document.createElement("h3");
  title.className = "course-title";
  title.textContent = one.emoji + " " + one.title;
  const price = document.createElement("span");
  price.className = "course-price";
  price.textContent = one.done ? "✅ сдан" : num(one.price) + " 💰";
  head.append(title, price);
  box.appendChild(head);

  if (one.note) {
    const note = document.createElement("p");
    note.className = "course-note";
    note.textContent = one.note;
    box.appendChild(note);
  }

  box.appendChild(
    paperRows([
      ["Учиться", one.weeks_text + " · " + one.lessons + " занятий"],
      ["Занятие", one.lesson_hours + " ч, по будням " + one.window],
      // Где учиться, говорим только если это другой дом: иначе строка
      // повторяет заголовок экрана
      ["Где", one.elsewhere ? one.place_title : ""],
      ["Экзамен", one.exam_size + " вопросов, нужно " + one.pass_mark],
      ["Диплом", one.diploma_title],
    ])
  );

  if (one.done) return box;
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Записаться · " + num(one.price) + " 💰", {
      disabled: !one.open || one.price > (data.credits || 0),
      hint: one.open
        ? "Не хватает кредитов."
        : "Сперва доучись то, на чём стоишь.",
      onClick: () =>
        askConfirm(
          "Записаться на «" + one.title + "»?",
          "Спишется " + num(one.price) + " 💰. Деньги за учёбу не возвращают."
        ).then((ok) => {
          if (ok) studyAction({ action: "enrol", course: one.code });
        }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Свой курс: сколько отстояно, что дальше и где это дальше. */
function myCourseBox(mine) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Ты учишься: " + mine.title;
  box.appendChild(head);

  const bar = document.createElement("div");
  bar.className = "hours";
  const line = document.createElement("div");
  line.className = "hours-line";
  const fill = document.createElement("div");
  fill.className = "hours-fill";
  fill.style.width = mine.percent + "%";
  line.appendChild(fill);
  const text = document.createElement("div");
  text.className = "hours-text";
  text.textContent =
    "Занятий " + mine.lessons_done + " из " + mine.lessons
    + (mine.learned ? " — курс отучен" : "");
  bar.append(line, text);
  box.appendChild(bar);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent = studyHint(mine);
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (!mine.learned) {
    buttons.appendChild(
      button("Пойти на занятие · " + mine.lesson_hours + " ч", {
        disabled: !mine.can_attend,
        hint: studyHint(mine),
        onClick: () => studyAction({ action: "attend" }),
      })
    );
  } else {
    buttons.appendChild(
      button("Сдавать экзамен", {
        disabled: !mine.exam_open || !mine.at_house,
        hint: mine.at_house
          ? "Пересдача раз в неделю: " + mine.retry_at
          : "Экзамен принимают в приёмной.",
        onClick: () => studyAction({ action: "exam" }),
      })
    );
  }
  buttons.appendChild(
    button("Бросить курс", {
      secondary: true,
      onClick: () =>
        askConfirm(
          "Бросить «" + mine.title + "»?",
          "Деньги за учёбу не возвращают, занятия обнулятся."
        ).then((ok) => {
          if (ok) studyAction({ action: "leave" });
        }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Почему кнопка занятия не нажимается — одной строкой. */
function studyHint(mine) {
  if (mine.learned) {
    return mine.exam_open
      ? "Курс отучен. Экзамен принимают в приёмной: " + mine.exam_size
        + " вопросов, нужно " + mine.pass_mark + "."
      : "Экзамен не сдан. Пересдача " + mine.retry_at + ".";
  }
  if (!mine.at_place) return "Занятия идут в другом доме: " + mine.place_title + ".";
  if (mine.today) return "На сегодня занятие отстояно. Приходи завтра.";
  if (!mine.open_now) return "Сейчас не учебное время. По будням " + mine.window + ".";
  if (!mine.fits) return "До конца приёма меньше двух часов. Приходи завтра.";
  return "Занятие идёт " + mine.lesson_hours + " часа. Уйти с него нельзя.";
}

/** Идёт занятие: часы тикают на странице, время считает сервер. */
function lessonBox(data) {
  const box = document.createElement("section");
  box.className = "shift";
  const head = document.createElement("div");
  head.className = "shift-head";
  head.textContent = "Занятие идёт";
  const clock = document.createElement("div");
  clock.className = "shift-clock";
  clock.id = "study-clock";
  box.append(head, clock);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    "Занятие уже засчитано. Из дома не выйти, пока оно не кончится — "
    + "ты на учёбе.";
  box.appendChild(note);
  return box;
}

function startStudyClock() {
  stopStudyClock();
  studyTimer = setInterval(tickStudy, 1000);
  tickStudy();
}

function stopStudyClock() {
  if (studyTimer) clearInterval(studyTimer);
  studyTimer = null;
}

function tickStudy() {
  const shown = el("study-clock");
  if (!shown || !studyData || !studyData.lesson) return;
  const left = Math.max(
    0,
    studyData.lesson.until - Math.floor(Date.now() / 1000)
  );
  if (!left) {
    stopStudyClock();
    loadStudy();
    return;
  }
  shown.textContent = "Осталось " + fullClock(left);
}

/** Выпускной билет: десять вопросов на одном экране и одна кнопка.
 *
 * `studyExamBox`, а не `examBox`: тем именем зовётся билет автошколы,
 * и в одном файле две функции с одним именем — это одна функция,
 * последняя. Экзамен по ПДД после такого показывал пустоту.
 */
function studyExamBox() {
  const box = document.createElement("section");
  box.className = "quiz";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = studyExam.title;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "screen-note";
  note.textContent =
    studyExam.questions.length + " вопросов про " + studyExam.subject
    + ". Нужно " + studyExam.need + " верных. Пересдача через неделю.";
  box.appendChild(note);

  studyExam.questions.forEach((question, index) => {
    box.appendChild(studyExamQuestion(question, index));
  });

  const row = document.createElement("div");
  row.className = "quiz-buttons";
  row.appendChild(
    button("Сдать", {
      disabled: studyExam.chosen.filter((one) => one !== undefined).length
        < studyExam.questions.length,
      hint: "Ответь на все вопросы.",
      onClick: () =>
        studyAction({ action: "pass", answers: studyExam.chosen }),
    })
  );
  row.appendChild(
    button("Передумал", {
      secondary: true,
      onClick: () => {
        studyExam = null;
        renderStudy(studyData);
      },
    })
  );
  box.appendChild(row);
  return box;
}

function studyExamQuestion(question, index) {
  const box = document.createElement("div");
  box.className = "question";
  const text = document.createElement("div");
  text.className = "question-text";
  text.textContent = index + 1 + ". " + question.text;
  box.appendChild(text);

  question.options.forEach((option, at) => {
    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "answer" + (studyExam.chosen[index] === at ? " on" : "");
    pick.textContent = option;
    pick.addEventListener("click", () => {
      studyExam.chosen[index] = at;
      renderStudy(studyData);
    });
    box.appendChild(pick);
  });
  return box;
}

// ---------- почта: посылки между бойцами ----------
//
// Две вкладки. «Отправить» — рюкзак: выбрал вещь, написал ник, назначил
// цену и срок. «Посылки» — две полки: что пришло тебе и что ты отправил
// сам. Вторая ничего не делает и нужна ровно затем, чтобы знать, у кого
// твоя вещь и сколько ей там лежать.

let postData = null;
let postBusy = false;
let postTab = "send";
// Что выбрано и написано в форме отправки. Форма перерисовывается от
// каждого нажатия — выбрали вещь, сменили срок, — и набранное должно
// это переживать: иначе ник стирается ровно в тот миг, когда он нужен
let postItem = 0;
let postTerm = "long";
let postWho = "";
let postCod = "0";
const POST_TABS = [
  ["send", "📦 Отправить"],
  ["parcels", "📬 Посылки"],
];

async function loadPost() {
  try {
    const response = await fetch("api/post", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("post-note").textContent = "Почта не открылась.";
      return;
    }
    renderPost(await response.json());
  } catch (error) {
    el("post-note").textContent = error.message;
  }
}

async function postAction(payload) {
  if (postBusy) return;
  postBusy = true;
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/post", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Почта", data.error || "Не получилось.");
      return;
    }
    if (payload.action === "send") {
      postItem = 0;
      postWho = "";
      postCod = "0";
    }
    renderPost(data);
    if (data.card) render(data.card, true);
    if (data.said) popup("Почта", data.said);
  } catch (error) {
    popup("Почта", error.message);
  } finally {
    postBusy = false;
  }
}

function pickPostTab(name) {
  postTab = name;
  if (postData) renderPost(postData);
  else paintPostTabs();
}

function paintPostTabs() {
  POST_TABS.forEach(([code]) => {
    el("post-" + code).classList.toggle("hidden", code !== postTab);
  });
}

function renderPost(data) {
  postData = data;
  el("shop-purse-post").textContent = "";
  el("shop-purse-post").appendChild(purse(data.credits));
  el("post-note").textContent = data.said || data.note;

  const tabs = el("post-tabs");
  tabs.textContent = "";
  POST_TABS.forEach(([code, label]) => {
    const count = code === "parcels" ? data.inbox.length : 0;
    tabs.appendChild(
      chip(count ? label + " · " + count : label, postTab === code, () =>
        pickPostTab(code)
      )
    );
  });
  paintPostTabs();

  renderSendTab(data);
  renderParcelsTab(data);
}

/** Вкладка «Отправить»: форма сверху, рюкзак под ней. */
function renderSendTab(data) {
  const body = el("post-send");
  body.textContent = "";
  body.appendChild(walletBar(data.purse, loadPost));
  body.appendChild(sendBox(data));
}

function sendBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Отправить посылку · " + num(data.price) + " 💰";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Вещь уйдёт названному бойцу. Наложенный платёж — цена, которую он " +
    "заплатит на почте; она придёт тебе. Отправка не возвращается.";
  box.appendChild(note);

  // Поля с подписями: в числовом поле стоит ноль, и без подписи понять,
  // что это наложенный платёж, нельзя
  const who = document.createElement("input");
  who.type = "text";
  who.className = "field-input";
  who.id = "post-who";
  who.placeholder = "Ник бойца";
  who.value = postWho;
  who.addEventListener("input", () => {
    postWho = who.value;
  });
  box.appendChild(field("Кому отправить", who));

  const price = document.createElement("input");
  price.type = "number";
  price.inputMode = "numeric";
  price.min = "0";
  price.max = String(data.max_cod);
  price.value = postCod;
  price.className = "field-input";
  price.id = "post-cod";
  price.addEventListener("input", () => {
    postCod = price.value;
  });
  box.appendChild(field("Наложенный платёж, 💰 (0 — подарок)", price));

  // Срок хранения: пузырями, как вкладки — выбор из трёх
  const terms = document.createElement("div");
  terms.className = "bubbles";
  terms.id = "post-terms";
  data.terms.forEach((term) => {
    terms.appendChild(
      chip(term.title, postTerm === term.code, () => {
        postTerm = term.code;
        if (postData) renderPost(postData);
      })
    );
  });
  box.appendChild(field("Срок хранения", terms));

  if (!data.bag.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent = "Рюкзак пуст. Надетое сначала снимают в инвентаре.";
    box.appendChild(empty);
    return box;
  }
  data.bag.forEach((one) => {
    const row = thingCard(one, 0, false, true);
    if (one.id === postItem) row.classList.add("picked");
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button(one.id === postItem ? "Отправить" : "Выбрать", {
        secondary: one.id !== postItem,
        disabled: !data.can_pay,
        hint: "На отправку не хватает кредитов.",
        onClick: () => {
          if (one.id !== postItem) {
            postItem = one.id;
            renderPost(postData);
            return;
          }
          sendParcel(one, data);
        },
      })
    );
    row.querySelector(".thing-body").appendChild(buttons);
    box.appendChild(row);
  });
  return box;
}

async function sendParcel(item, data) {
  const who = el("post-who").value.trim();
  if (!who) {
    popup("Почта", "Напиши ник того, кому отправляешь.");
    return;
  }
  const cod = Math.max(0, Math.floor(Number(el("post-cod").value) || 0));
  const term = (data.terms.find((one) => one.code === postTerm) || {}).title;
  const ok = await askConfirm(
    "Отправить «" + item.title + "»?",
    "Получатель — " + who + ". " +
      (cod ? "Наложенный платёж: " + cod + " 💰. " : "Без платежа, подарком. ") +
      "Срок хранения: " + (term || "").toLowerCase() + ". " +
      "За отправку спишется " + data.price + " 💰, и они не возвращаются.",
    "Отправить"
  );
  if (!ok) return;
  postAction({
    action: "send",
    item: item.id,
    nickname: who,
    price: cod,
    term: postTerm,
  });
}

/** Вкладка «Посылки»: что пришло тебе и что ты отправил. */
function renderParcelsTab(data) {
  const body = el("post-parcels");
  body.textContent = "";
  body.appendChild(walletBar(data.purse, loadPost));
  body.appendChild(inboxBox(data));
  body.appendChild(outboxBox(data));
}

function inboxBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Тебе · " + data.inbox.length;
  box.appendChild(head);

  if (!data.inbox.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent = "Посылок нет. Пусто на полке — не беда.";
    box.appendChild(empty);
    return box;
  }
  data.inbox.forEach((one) => box.appendChild(parcelCard(one, true)));
  return box;
}

function outboxBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Отправлено · " + data.outbox.length;
  box.appendChild(head);

  if (!data.outbox.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent = "Твоих посылок на почте нет.";
    box.appendChild(empty);
    return box;
  }
  data.outbox.forEach((one) => box.appendChild(parcelCard(one, false)));
  return box;
}

/** Карточка посылки: вещь, от кого или кому, платёж и срок. */
function parcelCard(parcel, mine) {
  const row = thingCard(parcel, 0, false, true);
  row.classList.add("parcel");
  if (parcel.back) row.classList.add("back");
  const body = row.querySelector(".thing-body");

  const who = document.createElement("div");
  who.className = "thing-note";
  who.textContent = parcel.back
    ? "Возврат · не забрал: " + parcel.to + " · " + parcel.sent
    : (mine ? "От: " + parcel.from : "Кому: " + parcel.to) + " · " + parcel.sent;
  body.appendChild(who);

  const terms = document.createElement("div");
  terms.className = "thing-note";
  terms.textContent =
    (parcel.due ? "Наложенный платёж: " + num(parcel.due) + " 💰" : "Подарок") +
    " · " +
    (parcel.forever
      ? "до востребования"
      : parcel.left ? "лежит ещё " + parcel.left : "срок вышел");
  body.appendChild(terms);

  if (!mine) return row;

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button(parcel.due ? "Забрать · " + num(parcel.due) + " 💰" : "Забрать", {
      disabled: !parcel.can_take,
      hint: "На выкуп посылки не хватает кредитов.",
      onClick: () => postAction({ action: "take", parcel: parcel.parcel }),
    })
  );
  if (!parcel.back) {
    buttons.appendChild(
      button("Отказаться", {
        secondary: true,
        onClick: async () => {
          const ok = await askConfirm(
            "Отказаться от посылки?",
            "«" + parcel.title + "» поедет обратно к бойцу " + parcel.from + ".",
            "Отказаться"
          );
          if (ok) postAction({ action: "refuse", parcel: parcel.parcel });
        },
      })
    );
  }
  body.appendChild(buttons);
  return row;
}

// ---------- жилой дом: аренда квартиры ----------
//
// Экран один на все четыре дома и держит две вкладки: подъезд и свою
// квартиру. Подъезд видят все — по нему и понятно, что свободно; вкладка
// своей квартиры появляется только у того, кто снимает её здесь. Сейф и
// кладовая рисуются теми же кусками, что склад семьи: устроены они
// одинаково, а слова у них свои.

let flatsData = null;
let flatsBusy = false;
let flatsTab = "stairs";
const FLATS_TABS = [
  ["stairs", "🚪 Подъезд"],
  ["home", "🏠 Моя квартира"],
];

async function loadFlats() {
  try {
    const response = await fetch("api/flats", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("flats-note").textContent = "Дом не открылся.";
      return;
    }
    renderFlats(await response.json());
  } catch (error) {
    el("flats-note").textContent = error.message;
  }
}

async function flatAction(payload) {
  if (flatsBusy) return;
  flatsBusy = true;
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/flats", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Жилой дом", data.error || "Не получилось.");
      return;
    }
    // Сняли квартиру — показываем её: за этим и шли
    if (payload.action === "rent") flatsTab = "home";
    if (payload.action === "leave") flatsTab = "stairs";
    renderFlats(data);
    if (data.card) render(data.card, true);
  } catch (error) {
    popup("Жилой дом", error.message);
  } finally {
    flatsBusy = false;
  }
}

function pickFlatsTab(name) {
  flatsTab = name;
  if (flatsData) renderFlats(flatsData);
  else paintFlatsTabs();
}

function paintFlatsTabs() {
  FLATS_TABS.forEach(([code]) => {
    el("flats-" + code).classList.toggle("hidden", code !== flatsTab);
  });
}

function renderFlats(data) {
  flatsData = data;
  el("shop-purse-flats").textContent = "";
  el("shop-purse-flats").appendChild(purse(data.credits));
  el("flats-title").textContent = "🏠 " + data.title;
  el("flats-note").textContent = data.said || data.note;

  // Вкладка своей квартиры есть только у здешнего жильца: чужую семью и
  // чужой сейф никто не смотрит
  const home = Boolean(data.mine && data.mine.number);
  if (!home && flatsTab !== "stairs") flatsTab = "stairs";
  const tabs = el("flats-tabs");
  tabs.textContent = "";
  FLATS_TABS.forEach(([code, label]) => {
    if (code === "home" && !home) return;
    tabs.appendChild(chip(label, flatsTab === code, () => pickFlatsTab(code)));
  });
  paintFlatsTabs();

  renderStairs(data);
  renderHome(data);
}

/** Подъезд: этажи с квартирами, цена и кто за дверью. */
function renderStairs(data) {
  const body = el("flats-stairs");
  body.textContent = "";
  body.appendChild(walletBar(data.purse, loadFlats));
  body.appendChild(offerBox(data));
  if (data.elsewhere && data.elsewhere.number) {
    body.appendChild(elsewhereBox(data.elsewhere));
  }
  (data.levels || []).forEach((level) => body.appendChild(floorBox(level, data)));
}

/** Что сдают в этом доме: цена, вместимость и сколько свободно. */
function offerBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent =
    data.floors + " этажа · квартир " + data.flats + " · месяц " +
    data.rent_days + " дней";
  box.appendChild(head);

  (data.rooms || []).forEach((kind) => {
    const row = document.createElement("div");
    row.className = "offer-row";
    const title = document.createElement("span");
    title.className = "offer-title";
    title.textContent =
      kind.title.charAt(0).toUpperCase() + kind.title.slice(1) +
      " · " + kind.slots + " вещей";
    const free = document.createElement("span");
    free.className = "offer-free";
    free.textContent = "свободно " + kind.free + " из " + kind.total;
    const price = document.createElement("span");
    price.className = "offer-price";
    price.textContent = num(kind.price) + " 💰/мес";
    row.append(title, free, price);
    box.appendChild(row);
  });
  return box;
}

/** Своя квартира в другом доме: здесь можно только посмотреть. */
function elsewhereBox(mine) {
  const box = document.createElement("div");
  box.className = "thing";
  const body = document.createElement("div");
  body.className = "thing-body";

  const title = document.createElement("div");
  title.className = "thing-title";
  title.textContent = "🏠 " + mine.house_title + ", " + mine.title;
  body.appendChild(title);

  const note = document.createElement("div");
  note.className = "thing-note";
  note.textContent = mine.paid
    ? "Оплачена ещё " + mine.left + ". Квартира на бойца одна."
    : "Аренда кончилась. Освободят через " + mine.grace_left + ".";
  body.appendChild(note);

  box.appendChild(body);
  return box;
}

/** Этаж: его квартиры по порядку номеров. */
function floorBox(level, data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = level.level + "-й этаж";
  box.appendChild(head);

  level.flats.forEach((flat) => box.appendChild(flatRow(flat, data)));
  return box;
}

function flatRow(flat, data) {
  // Строка, а не карточка: квартир в подъезде шестнадцать, и каждая
  // карточкой превращала бы дом в простыню. Номер, комнатность и одна
  // кнопка — больше про дверь сказать нечего
  const box = document.createElement("div");
  box.className = "flat-row" + (flat.mine ? " me" : "");

  const number = document.createElement("span");
  number.className = "flat-no";
  number.textContent = (flat.mine ? "✅ " : "") + flat.title;
  box.appendChild(number);

  const kind = document.createElement("span");
  kind.className = "flat-kind";
  kind.textContent = flat.rooms_title + " · " + flat.slots + " вещей";
  box.appendChild(kind);

  if (flat.mine) {
    box.appendChild(
      button("Моя", { secondary: true, onClick: () => pickFlatsTab("home") })
    );
  } else if (flat.taken) {
    const who = document.createElement("span");
    who.className = "flat-tenant";
    who.textContent = flat.tenant || "занята";
    box.appendChild(who);
  } else {
    box.appendChild(
      button("Снять · " + num(flat.price) + " 💰", {
        disabled: !flat.can_rent || flat.price > spendable(data),
        hint: flat.can_rent
          ? "Не хватает кредитов на месяц."
          : "Квартира на бойца одна: сперва выселись из своей.",
        onClick: () => rentFlat(flat),
      })
    );
  }
  return box;
}

async function rentFlat(flat) {
  const ok = await askConfirm(
    "Снять " + flat.title + "?",
    flat.rooms_title.charAt(0).toUpperCase() + flat.rooms_title.slice(1) +
      ", " + flat.floor + "-й этаж. Спишется " + flat.price +
      " 💰 за месяц вперёд.",
    "Снять"
  );
  if (ok) flatAction({ action: "rent", flat: flat.number });
}

/** Моя квартира: срок, сейф и кладовая. */
function renderHome(data) {
  const body = el("flats-home");
  body.textContent = "";
  const mine = data.mine || {};
  if (!mine.number) return;
  body.appendChild(leaseBox(mine, data));
  body.appendChild(flatVaultBox(data.pantry, data));
  body.appendChild(pantryBox(data.pantry));
  if (data.parking && data.parking.mine) {
    body.appendChild(
      parkingBox(
        data.parking,
        flatAction,
        "🅿️ Место под машину",
        "Место при квартире одно, и оно твоё: машина стоит во дворе, "
          + "пока не понадобится."
      )
    );
  }
}

/** Карточка съёма: адрес, срок и две кнопки — продлить и выселиться. */
function leaseBox(mine, data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = mine.title + " · " + mine.rooms_title;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    mine.floor + "-й этаж · снята " + mine.rented +
    " · кладовая на " + mine.slots + " вещей";
  box.appendChild(note);

  const term = document.createElement("p");
  term.className = mine.paid ? "lease-term" : "lease-term late";
  term.textContent = mine.paid
    ? "Оплачена до " + mine.paid_until + " · осталось " + mine.left
    : "Аренда кончилась " + mine.paid_until + " · освободят через " +
      mine.grace_left;
  box.appendChild(term);

  box.appendChild(walletBar(data.purse, loadFlats));

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Продлить · " + num(mine.price) + " 💰", {
      disabled: mine.price > spendable(data),
      hint: "Не хватает кредитов на месяц.",
      onClick: () => flatAction({ action: "extend" }),
    })
  );
  buttons.appendChild(
    button("Выселиться", {
      secondary: true,
      onClick: async () => {
        const ok = await askConfirm(
          "Выселиться из " + mine.title + "?",
          "Вещи из кладовой вернутся в рюкзак, кредиты из сейфа — на руки. " +
            "Квартиру сдадут другому.",
          "Подтвердить"
        );
        if (ok) flatAction({ action: "leave" });
      },
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Сейф квартиры: кладёт и берёт только хозяин. */
function flatVaultBox(pantry, data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Сейф квартиры";
  box.appendChild(head);
  box.appendChild(vaultSum(pantry.vault));

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = pantry.locked
    ? "Квартира заперта: пока аренда не продлена, сейф не открыть."
    : "Деньги в сейфе лежат отдельно от наличных и ждут тебя здесь.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Внести", {
      disabled: pantry.locked,
      hint: "Сперва продли аренду.",
      onClick: () =>
        openMoneySheet({
          title: "Внести в сейф",
          note:
            "Из того кошелька, которым ты платишь здесь: " +
            num(spendable(data)) + " 💰",
          max: spendable(data),
          hint: "Платить нечем.",
          onSum: (amount) => flatAction({ action: "deposit", amount: amount }),
        }),
    })
  );
  buttons.appendChild(
    button("Снять", {
      secondary: true,
      disabled: pantry.locked || !pantry.vault,
      hint: pantry.locked ? "Сперва продли аренду." : "Сейф пуст.",
      onClick: () =>
        openMoneySheet({
          title: "Снять из сейфа",
          note: "В сейфе " + num(pantry.vault) + " 💰. Снятое ляжет наличными",
          max: pantry.vault,
          hint: "Сейф пуст.",
          onSum: (amount) => flatAction({ action: "cash", amount: amount }),
        }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Кладовая: шесть мест на комнату, и пустые тоже видно. */
function pantryBox(pantry) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent =
    "Кладовая · " + pantry.items.length + " из " + pantry.slots;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = pantry.locked
    ? "Квартира заперта: вещи лежат на месте, но достать их можно только " +
      "после продления."
    : "Кладут и забирают здесь же: вещи из кладовой в бой не берут.";
  box.appendChild(note);

  box.appendChild(
    shelfGrid({
      id: "pantry-grid",
      slots: pantry.slots,
      items: pantry.items,
      title: (one) => one.title + (one.when ? " · положено " + one.when : ""),
      onThing: (one) =>
        openThingSheet({
          thing: one,
          note: one.when ? "Лежит с " + one.when : "Лежит в кладовой",
          onTake: pantry.locked
            ? null
            : (thing) => flatAction({ action: "take", item: thing.id }),
          denial: "Квартира заперта: сперва продли аренду.",
        }),
      onFree: () => {
        if (pantry.locked) {
          popup("Кладовая", "Квартира заперта: сперва продли аренду.");
          return;
        }
        openPickSheet({
          bag: pantry.bag,
          free: pantry.free,
          note: "Свободных мест: " + pantry.free,
          onPick: (one) => flatAction({ action: "stash", item: one.id }),
        });
      },
    })
  );
  return box;
}

// ---------- мафия: особняк и своя семья ----------

// ---------- особняк ----------

async function loadMafia() {
  try {
    const response = await fetch(
      "api/mafia" + (mafiaOpen ? "?clan=" + mafiaOpen : ""), {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      el("mafia-note").textContent = "Особняк не открылся.";
      return;
    }
    renderMafia(await response.json());
  } catch (error) {
    el("mafia-note").textContent = error.message;
  }
}

async function mafiaAction(payload) {
  if (mafiaBusy) return;
  mafiaBusy = true;
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/mafia", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      // Какой клан открыт, страница помнит сама: сервер вернёт его же
      body: JSON.stringify(Object.assign({ open: mafiaOpen }, payload)),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Особняк мафии", data.error || "Не получилось.");
      return;
    }
    signPicked = "";
    nameTyped = "";
    renderMafia(data);
    if (data.card) render(data.card, true);
  } catch (error) {
    popup("Особняк мафии", error.message);
  } finally {
    mafiaBusy = false;
  }
}

/** Открыть клан из списка: за составом сервер сходит сам. */
function openClan(id) {
  mafiaOpen = id;
  clanTab = "family";
  loadMafia();
}

/** Вернуться к списку кланов. */
function backToClans() {
  mafiaOpen = 0;
  loadMafia();
}

function pickClanTab(name) {
  clanTab = name;
  if (mansionData) renderMafia(mansionData);
  else paintMafiaTabs();
}

function paintMafiaTabs() {
  const open = Boolean(mafiaOpen);
  el("mafia-clans").classList.toggle("hidden", open);
  CLAN_TABS.forEach(([code]) => {
    el("mafia-" + code).classList.toggle("hidden", !open || code !== clanTab);
  });
}

function renderMafia(data) {
  mansionData = data;
  el("shop-purse-mafia").textContent = "";
  el("shop-purse-mafia").appendChild(purse(data.credits));

  // Клан могли распустить или нас из него выгнать, пока он был открыт:
  // сервер вернёт пустую страницу, и мы возвращаемся к списку
  const opened = data.opened || {};
  if (!opened.id) mafiaOpen = 0;
  else mafiaOpen = opened.id;
  // Имущество и настройки — дела семьи: у чужого клана их нет вовсе
  if (!opened.mine && clanTab !== "family") clanTab = "family";

  el("mafia-note").textContent = data.said || mafiaNote(data, opened);

  const tabs = el("mafia-tabs");
  tabs.textContent = "";
  if (!mafiaOpen) {
    tabs.appendChild(chip("🎩 Кланы", true, () => backToClans()));
  } else {
    tabs.appendChild(chip("← Кланы", false, () => backToClans()));
    CLAN_TABS.forEach(([code, label]) => {
      if (code !== "family" && !opened.mine) return;
      tabs.appendChild(chip(label, clanTab === code, () => pickClanTab(code)));
    });
    // Война за территории — дело своей семьи, и вход в неё стоит среди
    // её вкладок. Чужому клану её не показывают вовсе: кто где воюет,
    // не его забота
    if (opened.mine) {
      tabs.appendChild(chip("🚩 Территории", false, () => openTurf("mafia")));
    }
  }
  paintMafiaTabs();

  renderClansTab(data);
  renderFamilyTab(opened);
  renderEstateTab(opened.estate || {});
  renderSettingsTab(opened, data);
}

/** Строка сверху: в списке — своя, в клане — про этот клан. */
function mafiaNote(data, opened) {
  if (!opened.id) return data.note;
  const clan = opened.clan || {};
  return (
    clan.name + " · в семье " + clan.members + " из " + clan.max_members +
    (opened.mine ? " · твой чин: " + (clan.rank_title || "") : "") +
    (clan.founded ? " · с " + clan.founded : "")
  );
}

/** Вкладка «Кланы»: список города. Свой с галочкой, чужие с дверью. */
function renderClansTab(data) {
  const body = el("mafia-clans");
  body.textContent = "";
  if (!data.in_clan) body.appendChild(foundBox(data));
  // Чем платить за клан и за смену имени: тот же выбор, что в лавке
  body.appendChild(walletBar(data.purse, loadMafia));
  body.appendChild(clansBox(data));
}

/** Вкладка «Состав»: три чина и кнопки старших. */
function renderFamilyTab(opened) {
  const body = el("mafia-family");
  body.textContent = "";
  if (!opened.id) return;
  body.appendChild(familyHead(opened));
  (opened.ranks || []).forEach((rank) => {
    if (!rank.members.length && rank.code !== "capo") return;
    body.appendChild(rankBox(rank, opened));
  });
}

/** Шапка состава: знак, имя семьи и её размер. */
function familyHead(opened) {
  const clan = opened.clan || {};
  const box = document.createElement("div");
  box.className = "clan-head";
  clanMarks(clan).forEach((mark) => {
    mark.classList.add("big");
    box.appendChild(mark);
  });
  const text = document.createElement("div");
  text.className = "clan-head-text";
  const name = document.createElement("div");
  name.className = "clan-head-name";
  name.textContent = clan.name || "";
  const note = document.createElement("div");
  note.className = "thing-note";
  note.textContent =
    "В семье " + clan.members + " из " + clan.max_members +
    (opened.mine ? " · твой чин: " + (clan.rank_title || "") : "") +
    (clan.founded ? " · семья с " + clan.founded : "");
  text.append(name, note);
  box.appendChild(text);
  return box;
}

/** Вкладка «Настройки»: заявки, приглашения, права и имя семьи.
 *
 * Всё, что меняет саму семью, собрано здесь: состав остался списком
 * людей, а дела — отдельной вкладкой. Мафиози в ней видит только то,
 * что его дела тут не решаются.
 */
function renderSettingsTab(opened, data) {
  const body = el("mafia-settings");
  body.textContent = "";
  if (!opened.id || !opened.mine) return;

  if (!opened.can_admin) {
    const note = document.createElement("p");
    note.className = "screen-note";
    note.textContent =
      "Заявки, приглашения и имя семьи решают Дон и приближённые.";
    body.appendChild(note);
    return;
  }
  body.appendChild(requestsBox(opened));
  body.appendChild(inviteBox(opened));
  if (opened.is_don) {
    body.appendChild(handoverBox(opened));
    body.appendChild(renameShelf(opened));
  }
}

/** Имя семьи: поле со своей полкой — его меняет Дон и платит за это. */
function renameShelf(opened) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Сменить имя";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Имя семьи меняют не чаще раза в " + opened.rename_days + " дней, и " +
    "стоит это " + opened.rename_price + " 💰.";
  box.appendChild(note);

  box.appendChild(renameBox(opened.clan || {}, opened));
  return box;
}

/** Передача прав: кнопка, за которой окно со списком семьи. */
function handoverBox(opened) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Передать права";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Новый Дон получит все дела семьи. Ты останешься в ней тем, кого " +
    "выберешь сам.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Выбрать преемника", {
      secondary: true,
      disabled: (opened.members || []).length < 2,
      hint: "Передавать дела пока некому: в семье ты один.",
      onClick: () => handOver(opened),
    })
  );
  box.appendChild(buttons);
  return box;
}

// ---------- сейф и полки: общее у семьи и у квартиры ----------
//
// Устроены они одинаково: остаток одним числом, кнопки «внести» и
// «снять», решётка полок и три окна — сумма, вещь с полки и выбор вещи
// из рюкзака. Разница между складом семьи и кладовой квартиры — в прозе
// и в том, кому дают брать; поэтому здесь механика, а слова приходят с
// вызовом. Кнопки страница прячет по тому же признаку, по которому
// сервер отказывает, но решает всё равно сервер: спрятанная кнопка
// обходится запросом мимо интерфейса.

/** Остаток сейфа одним числом. */
function vaultSum(money) {
  const sum = document.createElement("div");
  sum.className = "vault-sum";
  sum.textContent = num(money) + " 💰";
  return sum;
}

/** Окно суммы: сколько внести или снять. `opts.onSum(amount)`.
 *
 * `opts.min` — нижняя граница, если она есть: у вклада и кредита суммой
 * в один кредит ничего не делают, и отказ лучше показать до запроса.
 */
function openMoneySheet(opts) {
  const money = Math.max(0, opts.max || 0);
  const least = Math.max(1, opts.min || 1);
  openSheet(opts.title, opts.note, true);
  const list = el("sheet-list");

  const field = document.createElement("input");
  field.type = "number";
  field.inputMode = "numeric";
  field.min = String(least);
  field.max = String(money);
  field.value = money >= least ? String(least) : "0";
  field.className = "field-input";
  field.id = "vault-sum";
  list.appendChild(field);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Подтвердить", {
      disabled: money < least,
      hint: opts.hint,
      onClick: () => {
        const amount = Math.floor(Number(el("vault-sum").value) || 0);
        if (amount <= 0) {
          popup(opts.title, "Напиши число больше нуля.");
          return;
        }
        if (amount < least) {
          popup(opts.title, "Меньше " + num(least) + " 💰 нельзя.");
          return;
        }
        closeSheet();
        opts.onSum(amount);
      },
    })
  );
  buttons.appendChild(
    button("Отменить", { secondary: true, onClick: () => closeSheet() })
  );
  list.appendChild(buttons);
}

/** Решётка полок: занятые с картинкой, свободные с плюсом. */
function shelfGrid(opts) {
  const grid = document.createElement("div");
  grid.className = "shelf-grid";
  grid.id = opts.id || "shelf-grid";
  for (let place = 0; place < (opts.slots || 0); place += 1) {
    const thing = opts.items[place];
    const cell = document.createElement("button");
    cell.type = "button";
    if (thing) {
      cell.className =
        "shelf-slot" + (thing.mod && thing.mod.level ? " tier" : "");
      cell.title = opts.title ? opts.title(thing) : thing.title;
      cell.appendChild(slotPicture(thing, thing.icon));
      cell.addEventListener("click", () => opts.onThing(thing));
    } else {
      cell.className = "shelf-slot free";
      cell.title = "Свободная полка";
      cell.textContent = "＋";
      cell.addEventListener("click", () => opts.onFree());
    }
    grid.appendChild(cell);
  }
  return grid;
}

/** Окно вещи с полки: что это и можно ли её забрать. */
function openThingSheet(opts) {
  const thing = opts.thing;
  openSheet(thing.title, opts.note || "", true);
  const list = el("sheet-list");
  list.appendChild(thingCard(thing, 0, false, true));

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (opts.onTake) {
    buttons.appendChild(
      button(opts.label || "Забрать себе", {
        onClick: () => {
          closeSheet();
          opts.onTake(thing);
        },
      })
    );
  } else if (opts.denial) {
    const no = document.createElement("p");
    no.className = "thing-note";
    no.textContent = opts.denial;
    list.appendChild(no);
  }
  buttons.appendChild(
    button("Закрыть", { secondary: true, onClick: () => closeSheet() })
  );
  list.appendChild(buttons);
}

/** Окно «что положить»: снятое из своего рюкзака. */
function openPickSheet(opts) {
  openSheet("Что положить", opts.note || "");
  const list = el("sheet-list");
  if (!opts.bag.length) {
    const empty = document.createElement("p");
    empty.className = "sheet-note";
    empty.textContent = "Рюкзак пуст. Надетое сначала снимают в инвентаре.";
    list.appendChild(empty);
    return;
  }
  opts.bag.forEach((one) => {
    const row = thingCard(one, 0, false, true);
    const buttons = document.createElement("div");
    buttons.className = "thing-buttons";
    buttons.appendChild(
      button("Положить", {
        disabled: !opts.free,
        hint: "Свободных полок нет.",
        onClick: () => {
          closeSheet();
          opts.onPick(one);
        },
      })
    );
    row.querySelector(".thing-body").appendChild(buttons);
    list.appendChild(row);
  });
}

// ---------- имущество семьи ----------
//
// Общий карман: кладут в него все, берут Дон и приближённые. Кнопки
// страница прячет по `can_take`, но отказывает сервер — спрятанная
// кнопка обходится запросом мимо интерфейса.

/** Вкладка «Имущество»: сейф с кредитами и склад на тридцать вещей. */
function renderEstateTab(estate) {
  const body = el("mafia-estate");
  body.textContent = "";
  if (!estate.in_clan) return;
  body.appendChild(vaultBox(estate));
  // Бонусный пулл стоит сразу под сейфом: в него он и придёт, и
  // смотрят на него там же, где на общие деньги
  const bonus = (mansionData || {}).bonus;
  if (bonus && bonus.rows) body.appendChild(bonusBox(bonus));
  body.appendChild(shelfBox(estate));
  body.appendChild(
    parkingBox(
      estate.garage || {},
      mafiaAction,
      "🅿️ Парковка особняка",
      "Гараж общий: ставят все свои, уезжают все свои — на любой из "
        + "стоящих. Чин тут ничего не решает."
    )
  );
  body.appendChild(robberyBoxFamily(estate.robbery || {}));
}

/** Гараж участка: две патрульные и машина начальника.

    Карточки те же, что в таксопарке, — гараж один и тот же, — но после
    кнопки перечитываем участок: экран здесь его, а не машинный. */
function stationGarageBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  const free = (data.garage || []).reduce((sum, one) => sum + one.free, 0);
  head.textContent = "🚓 Гараж участка";
  const count = document.createElement("span");
  count.className = "shelf-count";
  count.textContent = "свободно " + free;
  head.appendChild(count);
  box.appendChild(head);

  const list = document.createElement("div");
  list.className = "shelf-list";
  (data.garage || []).forEach((one) => {
    list.appendChild(garageCar(one, stationCarAction));
  });
  box.appendChild(list);
  return box;
}

async function stationCarAction(payload) {
  try {
    const data = await post("api/cars", payload);
    haptic((feedback) => feedback.impactOccurred("medium"));
    if (data.card) render(data.card, true);
    if (data.said) popup("Гараж участка", data.said);
  } catch (error) {
    popup("Гараж участка", error.message);
  }
  await loadPolice();
}

/** Парковка: что стоит и что можно поставить.
 *
 * Одна вёрстка на два дома — гараж особняка и место при квартире: это
 * одна и та же полка, только для машин, и разница между ними в числе
 * мест и в том, чью машину можно увести.
 *
 * `shared` — парковка общая: в особняке уезжают на любой стоящей
 * машине, и кнопка стоит у каждой. У квартиры парковка своя, и там
 * чужой машине взяться неоткуда. */
function parkingBox(parking, act, title, note) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  const cars = parking.cars || [];
  head.textContent = title + " · " + cars.length + " из " + (parking.slots || 0);
  box.appendChild(head);

  const said = document.createElement("p");
  said.className = "thing-note";
  said.textContent = parking.locked
    ? "Квартира заперта: машина стоит на месте, но выехать с него можно "
      + "только после продления."
    : note;
  box.appendChild(said);

  const list = document.createElement("div");
  list.className = "shelf-list";
  cars.forEach((one) =>
    list.appendChild(parkedCar(one, act, parking.locked, parking.shared))
  );
  box.appendChild(list);

  if (!parking.free || parking.locked) return box;
  const keys = parking.keys || [];
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  if (!keys.length) {
    const empty = document.createElement("p");
    empty.className = "shelf-empty";
    empty.textContent = cars.length
      ? "Свободных мест: " + parking.free + ". Других машин при себе нет."
      : "Место свободно. Машину покупают или снимают в автосалоне.";
    box.appendChild(empty);
    return box;
  }
  keys.forEach((one) => {
    buttons.appendChild(
      button("Поставить · " + one.title, {
        secondary: true,
        onClick: () => act({ action: "park", car: one.code }),
      })
    );
  });
  box.appendChild(buttons);
  return box;
}

/** Машина на парковке: чья она и можно ли её забрать.
 *
 * На общей парковке кнопка у каждой машины, и у чужой она говорит
 * прямо: не «забрать», а «уехать». Подпись с хозяином остаётся — по ней
 * видно, что машина тут не ничья, просто гараж общий. */
function parkedCar(one, act, locked, shared) {
  const box = carCard(one);
  box.appendChild(
    paperRows([
      ["Поставил", one.mine ? "ты" : one.owner],
      [one.own ? "Своя" : "Снята до", one.own ? "насовсем" : one.left_text],
    ])
  );
  if (!one.mine && !shared) return box;
  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button(one.mine ? "Забрать" : "Уехать на ней", {
      secondary: !one.mine,
      disabled: Boolean(locked),
      hint: "Квартира заперта: сперва продли аренду.",
      onClick: () => act({ action: "unpark", car: one.code, id: one.id }),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Ограбления: лицензии бойца и общая недельная цель семьи. */
function robberyBoxFamily(shop) {
  const box = document.createElement("section");
  box.className = "shelf";
  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Ограбления";
  box.appendChild(head);

  box.appendChild(
    paperRows([
      ["Нападений на руках", String(shop.left || 0)],
      ["В лицензии", (shop.pack || 0) + " нападений, без срока"],
      ["Цена", num(shop.price || 0) + " 💰"],
      ["Берут из кармана", (shop.share || 0) + "%"],
    ])
  );

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Лицензия — пачка прав на нападение или вмешательство: "
    + (shop.pack || 0) + " штук, и они не сгорают. "
    + "Деньги с ограбления идут тому, кто напал: помощникам ничего.";
  box.appendChild(note);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Взять лицензию · " + num(shop.price || 0) + " 💰", {
      onClick: () => mafiaAction({ action: "licence", count: 1 }),
    })
  );
  box.appendChild(buttons);

  // Цель общая: её закрывают все вместе, и премия тоже общая
  const goal = document.createElement("p");
  goal.className = "thing-note";
  goal.textContent = shop.done
    ? "Недельная цель закрыта: " + (shop.attacks || 0) + " из "
      + (shop.goal || 0) + ". Премия " + num(shop.reward || 0) + " 💰 в сейфе."
    : "Цель недели: " + (shop.attacks || 0) + " из " + (shop.goal || 0)
      + " нападений. Закроете — " + num(shop.reward || 0) + " 💰 в сейф.";
  box.appendChild(goal);
  return box;
}


/** Сейф: остаток видит вся семья, берут из него только старшие. */
function vaultBox(estate) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Сейф семьи";
  box.appendChild(head);
  box.appendChild(vaultSum(estate.vault));

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = estate.can_take
    ? "Кладут все, кто в семье. Брать можно тебе — ты из старших."
    : "Кладут все, кто в семье. Берут только Дон и приближённые.";
  box.appendChild(note);

  // Чем вносить: тот же выбор кошелька, что в лавке
  box.appendChild(walletBar(estate.purse, loadMafia));

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Внести", {
      onClick: () =>
        openMoneySheet({
          title: "Внести в сейф",
          note:
            "Из того кошелька, которым ты платишь здесь: " +
            num(spendable(estate)) + " 💰",
          max: spendable(estate),
          hint: "Платить нечем.",
          onSum: (amount) => mafiaAction({ action: "deposit", amount: amount }),
        }),
    })
  );
  if (estate.can_take) {
    buttons.appendChild(
      button("Снять", {
        secondary: true,
        disabled: !estate.vault,
        hint: "Сейф пуст.",
        onClick: () =>
          openMoneySheet({
            title: "Снять из сейфа",
            note:
              "В сейфе " + num(estate.vault) +
              " 💰. Снятое ляжет наличными",
            max: estate.vault,
            hint: "Сейф пуст.",
            onSum: (amount) => mafiaAction({ action: "cash", amount: amount }),
          }),
      })
    );
  }
  box.appendChild(buttons);
  return box;
}

/** Склад семьи: все его полки, и пустые тоже видно. */
function shelfBox(estate) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent =
    "Склад семьи · " + estate.items.length + " из " + estate.slots;
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent = estate.can_take
    ? "Кладут все, кто в семье. Забрать с полки можешь и ты."
    : "Кладут все, кто в семье. Забирают только Дон и приближённые.";
  box.appendChild(note);

  box.appendChild(
    shelfGrid({
      slots: estate.slots,
      items: estate.items,
      title: (one) => one.title + (one.by ? " · положил " + one.by : ""),
      onThing: (one) =>
        openThingSheet({
          thing: one,
          note:
            (one.by ? "Положил " + one.by : "Общая вещь семьи") +
            (one.when ? " · " + one.when : ""),
          onTake: estate.can_take
            ? (thing) => mafiaAction({ action: "take", item: thing.id })
            : null,
          denial: "Забирают с полок только Дон и приближённые.",
        }),
      onFree: () =>
        openPickSheet({
          bag: estate.bag,
          free: estate.free,
          note: "Свободных полок: " + estate.free,
          onPick: (one) => mafiaAction({ action: "stash", item: one.id }),
        }),
    })
  );
  return box;
}

/** Форма создания клана: имя, знак и тысяча кредитов. */
function foundBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Завести свой клан";
  box.appendChild(head);

  const note = document.createElement("p");
  note.className = "thing-note";
  note.textContent =
    "Цена — " + data.price + " 💰. Имя от " + data.name_min + " до " +
    data.name_max + " знаков, и его потом можно сменить за " +
    data.rename_price + " 💰, но не чаще раза в " + data.rename_days +
    " дней. Знак выбирается один раз и достаётся только твоей семье. " +
    "Ты станешь Доном.";
  box.appendChild(note);

  const name = document.createElement("input");
  name.type = "text";
  name.className = "field-input";
  name.id = "clan-name";
  name.maxLength = data.name_max;
  name.placeholder = "Имя клана";
  if (signPicked) {
    const chosen = data.signs.find((one) => one.code === signPicked);
    if (chosen) name.value = nameTyped || chosen.title;
  }
  name.addEventListener("input", () => {
    nameTyped = name.value;
  });
  box.appendChild(name);

  box.appendChild(signsGrid(data));

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Завести клан · " + data.price + " 💰", {
      disabled: !data.can_pay || !data.free_signs,
      hint: data.free_signs
        ? "Кредитов не хватает."
        : "Все знаки разобраны: свободного для новой семьи нет.",
      onClick: () => foundClan(),
    })
  );
  box.appendChild(buttons);
  return box;
}

/** Решётка знаков: занятые подписаны чужим именем и не выбираются. */
function signsGrid(data) {
  const grid = document.createElement("div");
  grid.className = "sign-grid";
  grid.id = "sign-grid";
  data.signs.forEach((sign) => {
    const cell = document.createElement("button");
    cell.type = "button";
    cell.className =
      "sign" + (sign.taken ? " taken" : "") +
      (sign.code === signPicked ? " picked" : "");
    cell.title = sign.taken ? sign.title + " · у клана «" + sign.owner + "»"
                            : sign.title;
    cell.disabled = Boolean(sign.taken);
    const pic = document.createElement("img");
    pic.src = sign.picture;
    pic.alt = sign.title;
    cell.appendChild(pic);
    cell.addEventListener("click", () => pickSign(sign));
    grid.appendChild(cell);
  });
  return grid;
}

/** Выбрать знак: он же подставляет имя, пока игрок не написал своё. */
function pickSign(sign) {
  haptic((feedback) => feedback.selectionChanged());
  signPicked = sign.code;
  const field = el("clan-name");
  if (field && !nameTyped) field.value = sign.title;
  if (mansionData) renderMafia(mansionData);
}

function foundClan() {
  const field = el("clan-name");
  const name = field ? field.value.trim() : "";
  if (!name) {
    popup("Особняк мафии", "У клана должно быть имя.");
    return;
  }
  if (!signPicked) {
    popup("Особняк мафии", "Выбери знак клана — он будет только твоим.");
    return;
  }
  mafiaAction({ action: "found", name: name, sign: signPicked });
}

/** Поле смены имени: его показывают Дону прямо в карточке своей семьи.
 *
 * Полем, а не всплывающим окном с вводом: такого окна в мини-аппе нет
 * вовсе, а `prompt` в телеграмовском вебвью не открывается.
 */
function renameBox(clan, data) {
  const box = document.createElement("div");
  box.className = "clan-rename";

  const field = document.createElement("input");
  field.type = "text";
  field.className = "field-input";
  field.id = "clan-rename";
  field.maxLength = data.name_max;
  field.placeholder = "Новое имя клана";
  field.disabled = !clan.can_rename;
  box.appendChild(field);

  box.appendChild(
    button("Сменить имя · " + data.rename_price + " 💰", {
      secondary: true,
      disabled: !clan.can_rename,
      hint:
        "Имя меняют не чаще раза в " + data.rename_days + " дней." +
        (clan.rename_at ? " Следующая смена — " + clan.rename_at + "." : ""),
      onClick: () => {
        const name = el("clan-rename").value.trim();
        if (!name) {
          popup("Особняк мафии", "Напиши новое имя клана.");
          return;
        }
        mafiaAction({ action: "rename", name: name });
      },
    })
  );
  return box;
}

/** Список кланов города: свой сверху, остальные по размеру.
 *
 * Строка, а не карточка с кнопками: нажатие на саму строку открывает
 * клан, а справа стоят значки дел — галочка своей семьи, крестик выхода
 * и дверь заявки. Словами они были бы вдвое длиннее строки, а дел у
 * бойца в чужом клане ровно одно.
 */
function clansBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Кланы города · " + data.clans.length;
  box.appendChild(head);

  if (!data.clans.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent = "Ни одной семьи. Заведи первую.";
    box.appendChild(empty);
    return box;
  }
  data.clans.forEach((clan) => box.appendChild(clanCard(clan, data)));
  return box;
}

function clanCard(clan, data) {
  const row = document.createElement("div");
  row.className = "clan-item" + (clan.mine ? " me" : "");

  // Сама строка — кнопка: по ней клан и открывается
  const open = document.createElement("button");
  open.type = "button";
  open.className = "clan-open";
  open.title = "Открыть клан «" + clan.name + "»";

  const pic = document.createElement("span");
  pic.className = "clan-item-pic";
  if (clan.emblem) {
    const sign = document.createElement("img");
    sign.src = clan.emblem;
    sign.alt = clan.name;
    pic.appendChild(sign);
  } else {
    pic.textContent = "🖤";
  }
  open.appendChild(pic);

  const text = document.createElement("span");
  text.className = "clan-item-text";
  const title = document.createElement("span");
  title.className = "clan-item-name";
  // Своя семья помечена галочкой: по ней и видно, где ты
  title.textContent = (clan.mine ? "✅ " : "") + clan.name;
  const size = document.createElement("span");
  size.className = "clan-item-size";
  size.textContent =
    "В семье " + clan.members + " из " + clan.max_members +
    (clan.founded ? " · с " + clan.founded : "");
  text.append(title, size);
  open.appendChild(text);
  open.addEventListener("click", () => openClan(clan.id));
  row.appendChild(open);

  const acts = document.createElement("div");
  acts.className = "clan-acts";
  if (clan.mine) {
    acts.appendChild(
      iconButton("✕", "Выйти из клана", async () => {
        const ok = await askConfirm(
          "Выйти из клана?",
          "Вы уверены, что хотите покинуть клан «" + clan.name + "»?" +
            (data.is_don
              ? " Дон уходит последним: если в семье есть люди, сперва передай дела."
              : " Вернуться можно будет только по новой заявке."),
          "Подтвердить"
        );
        if (ok) mafiaAction({ action: "leave" });
      })
    );
  } else if (clan.asked) {
    acts.appendChild(
      iconButton("⏳", "Отозвать заявку", () =>
        mafiaAction({ action: "withdraw", clan: clan.id })
      )
    );
  } else if (!data.in_clan) {
    // Дверь со стрелкой — «постучаться». Её видит только тот, кто сам
    // ни в какой семье: из двух семей сразу не выйдет
    acts.appendChild(
      iconButton(
        "➡️🚪",
        clan.full ? "В этой семье мест нет" : "Подать заявку",
        () => mafiaAction({ action: "apply", clan: clan.id }),
        clan.full
      )
    );
  }
  if (acts.children.length) row.appendChild(acts);
  return row;
}

/** Значок-кнопка: одно дело, один символ и подпись при наведении. */
function iconButton(glyph, title, onClick, locked) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "icon-btn" + (locked ? " off" : "");
  btn.textContent = glyph;
  btn.title = title;
  btn.setAttribute("aria-label", title);
  if (locked) {
    btn.addEventListener("click", () => popup("Кланы", title + "."));
  } else {
    btn.addEventListener("click", onClick);
  }
  return btn;
}

// ---------- своя семья ----------
//
// Своего экрана у семьи нет: состав и имущество лежат в особняке, а
// быстрая правка состава открывается окном из карточки. Чин меняют на
// ходу — за этим через полгорода не ходят, — и ручка `api/clan` места
// не проверяет нарочно. Окно и вкладка «Состав» рисуются одними и теми
// же кусками: список один, и собирать его дважды незачем.

async function loadClan() {
  try {
    const response = await fetch("api/clan", {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) {
      popup("Клан", "Состав не открылся.");
      return;
    }
    renderClanSheet(await response.json());
  } catch (error) {
    popup("Клан", error.message);
  }
}

/** Открыть окно состава: по имени клана в карточке. */
function openClanSheet() {
  haptic((feedback) => feedback.selectionChanged());
  clanSheetOpen = true;
  openSheet("Состав семьи", "Загружаю…");
  if (clanData) renderClanSheet(clanData);
  loadClan();
}

async function clanAction(payload) {
  if (clanBusy) return;
  clanBusy = true;
  try {
    haptic((feedback) => feedback.impactOccurred("light"));
    const response = await fetch("api/clan", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": (tg && tg.initData) || "",
      },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      popup("Клан", data.error || "Не получилось.");
      return;
    }
    renderClanSheet(data);
    if (data.card) render(data.card, true);
    // Особняк смотрит на те же чины: открыт — перечитываем и его
    if (lastTab === "mafia") loadMafia();
  } catch (error) {
    popup("Клан", error.message);
  } finally {
    clanBusy = false;
  }
}

/** Окно состава семьи: чины, заявки и кнопки старших.
 *
 * Рисуется только пока окно открыто: тот же ответ приходит и после
 * кнопки в особняке, и дорисовывать поверх закрытого окна незачем.
 */
function renderClanSheet(data) {
  clanData = data;
  if (!clanSheetOpen) return;
  if (!data.in_clan) {
    closeSheet();
    return;
  }
  const clan = data.clan;
  openSheet(
    clan.name,
    data.said ||
      "В семье " + clan.members + " из " + clan.max_members +
        " · твой чин: " + clan.rank_title
  );
  const list = el("sheet-list");
  if (data.can_admin) list.appendChild(requestsBox(data));
  // Общий счёт недели — выше состава: он про то, чем семья занята, а
  // не про то, кто в ней числится
  if (data.bonus && data.bonus.rows) list.appendChild(bonusBox(data.bonus));
  data.ranks.forEach((rank) => {
    if (!rank.members.length && rank.code !== "capo") return;
    list.appendChild(rankBox(rank, data));
  });
}

/** Ряд одного чина: Дон, приближённые или мафиози. */
function rankBox(rank, data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent =
    rank.title +
    (rank.limit
      ? " · " + rank.members.length + " из " + rank.limit
      : rank.members.length > 1 ? " · " + rank.members.length : "");
  box.appendChild(head);

  if (!rank.members.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent = "Пока никого.";
    box.appendChild(empty);
    return box;
  }
  rank.members.forEach((member) => {
    const tools = [];
    if (member.can_promote) {
      tools.push(
        button("Приблизить", {
          secondary: true,
          disabled: !data.free_capo_seats,
          hint: "Приближённых уже " + data.max_capos + ".",
          onClick: () => clanAction({ action: "promote", user: member.user_id }),
        })
      );
    }
    if (member.can_demote) {
      tools.push(
        button("Разжаловать", {
          secondary: true,
          onClick: () => clanAction({ action: "demote", user: member.user_id }),
        })
      );
    }
    if (member.can_expel) {
      tools.push(
        button("Выгнать", {
          onClick: async () => {
            const ok = await askConfirm(
              "Выгнать из семьи?",
              member.nickname + " покинет клан.",
              "Выгнать"
            );
            if (ok) clanAction({ action: "expel", user: member.user_id });
          },
        })
      );
    }
    box.appendChild(clanMemberRow(member, tools));
  });
  return box;
}

/** Передача прав: окно с выпадающим списком семьи и двумя кнопками.
 *
 * Список, а не вопрос на каждого бойца: в семье до двадцати пяти
 * человек, и кнопка «передать» у каждого из них превратила бы состав в
 * частокол. Вторым списком Дон выбирает, кем остаться сам: прежний Дон
 * из семьи не уходит, и чин его — его выбор, а не наш.
 */
function handOver(data) {
  const heirs = (data.members || []).filter((one) => !one.is_self);
  if (!heirs.length) {
    popup("Клан", "Передавать дела некому: в семье ты один.");
    return;
  }
  openSheet(
    "Передать права",
    "Новый Дон получит все дела семьи. Ты останешься в ней тем, кого выберешь.",
    true
  );
  const list = el("sheet-list");

  const heir = document.createElement("select");
  heir.className = "field-input";
  heir.id = "handover-heir";
  heirs.forEach((one) => {
    const pick = document.createElement("option");
    pick.value = String(one.user_id);
    pick.textContent = one.nickname + " · " + one.rank_title;
    heir.appendChild(pick);
  });
  list.appendChild(heir);

  const keep = document.createElement("select");
  keep.className = "field-input";
  keep.id = "handover-keep";
  [
    ["capo", "Сам остаюсь приближённым"],
    ["soldier", "Сам остаюсь мафиози"],
  ].forEach(([code, label]) => {
    const pick = document.createElement("option");
    pick.value = code;
    pick.textContent = label;
    keep.appendChild(pick);
  });
  list.appendChild(keep);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Подтвердить", {
      onClick: () => {
        const user = Number(el("handover-heir").value) || 0;
        const stay = el("handover-keep").value;
        closeSheet();
        clanAction({ action: "handover", user: user, keep: stay });
      },
    })
  );
  buttons.appendChild(
    button("Отменить", {
      secondary: true,
      // Окно одно на всю страницу: отмена возвращает тот список, поверх
      // которого эту форму открыли, а не оставляет пустой экран
      onClick: () => {
        if (clanSheetOpen && clanData) renderClanSheet(clanData);
        else closeSheet();
      },
    })
  );
  list.appendChild(buttons);
}

/** Заявки в семью: их разбирают старшие. */
function requestsBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Заявки · " + data.requests.length;
  box.appendChild(head);

  if (!data.requests.length) {
    const empty = document.createElement("p");
    empty.className = "thing-note";
    empty.textContent = "Заявок нет.";
    box.appendChild(empty);
  }
  data.requests.forEach((knock) => {
    box.appendChild(
      clanMemberRow(knock, [
        button("Принять", {
          onClick: () => clanAction({ action: "approve", user: knock.user_id }),
        }),
        button("Отклонить", {
          secondary: true,
          onClick: () => clanAction({ action: "decline", user: knock.user_id }),
        }),
      ])
    );
  });

  if (data.invites.length) {
    const sent = document.createElement("p");
    sent.className = "thing-note";
    sent.textContent =
      "Позваны и думают: " +
      data.invites.map((one) => one.nickname).join(", ") + ".";
    box.appendChild(sent);
  }
  return box;
}

/** Позвать бойца по нику: ответит он сам, окном при входе. */
function inviteBox(data) {
  const box = document.createElement("section");
  box.className = "shelf";

  const head = document.createElement("h2");
  head.className = "shelf-head";
  head.textContent = "Позвать в семью";
  box.appendChild(head);

  const field = document.createElement("input");
  field.type = "text";
  field.className = "field-input";
  field.id = "clan-invite";
  field.placeholder = "Ник бойца";
  box.appendChild(field);

  const buttons = document.createElement("div");
  buttons.className = "thing-buttons";
  buttons.appendChild(
    button("Позвать", {
      onClick: () => {
        const who = el("clan-invite").value.trim();
        if (!who) {
          popup("Клан", "Напиши ник того, кого зовёшь.");
          return;
        }
        clanAction({ action: "invite", nickname: who });
      },
    })
  );
  box.appendChild(buttons);
  return box;
}

// ---------- приглашение: окно при входе ----------

/** Показать первое приглашение, которое ждёт ответа. */
function showInvites(invites) {
  const veil = el("invite-veil");
  if (!invites || !invites.length) {
    veil.classList.add("hidden");
    return;
  }
  const knock = invites[0];
  // Одно и то же приглашение не навязываем дважды за сеанс: ответить на
  // него можно и позже, а окно поверх экрана мешает играть
  if (inviteShown === String(knock.clan_id)) return;
  inviteShown = String(knock.clan_id);

  el("invite-head").textContent = "Тебя зовут в семью";
  el("invite-note").textContent =
    (knock.by ? knock.by + " зовёт тебя " : "Тебя зовут ") +
    "в клан «" + knock.clan + "»." +
    (knock.when ? " Позвали " + knock.when + "." : "");
  const buttons = el("invite-buttons");
  buttons.textContent = "";
  buttons.appendChild(
    button("Вступить", {
      onClick: () => answerInvite({ action: "accept", clan: knock.clan_id }),
    })
  );
  buttons.appendChild(
    button("Отказаться", {
      secondary: true,
      onClick: () => answerInvite({ action: "refuse", clan: knock.clan_id }),
    })
  );
  veil.classList.remove("hidden");
}

async function answerInvite(payload) {
  el("invite-veil").classList.add("hidden");
  await clanAction(payload);
  await catchUp();
}

// Своя служба: по ней зажигается подпись под местоположением
let myService = null;

/** Строка клана в карточке и знаки у ника: и то и другое есть у мафии. */
function renderClanMarks(card) {
  const clan = card.clan || {};
  // Строку зажигает своя карточка, а не та, что открыта: чужую
  // открывают из списка клуба, и чужой семьёй не распоряжаются
  if (card.is_self) myClan = clan.emblem ? clan : null;
  if (card.is_self) myService = (card.service || {}).badge ? card.service : null;
  paintClanLine();
  paintDutyLine();
  // А знаки у ника — того бойца, чья карточка перед глазами
  ["hero-", "bag-"].forEach((prefix) => {
    const box = el(prefix + "clan");
    if (!box) return;
    box.textContent = "";
    clanMarks(clan).forEach((mark) => box.appendChild(mark));
    serviceMarks(card.service).forEach((mark) => box.appendChild(mark));
  });
}

/** Имя своей семьи под местоположением: вход в её состав. */
function paintClanLine() {
  const line = el("hero-clan-line");
  if (!line) return;
  line.classList.toggle("hidden", !myClan);
  line.textContent = "";
  if (!myClan) {
    // Из семьи вышли, а окно её состава осталось открытым — закрываем
    if (clanSheetOpen) closeSheet();
    clanData = null;
    return;
  }
  clanMarks(myClan).forEach((mark) => line.appendChild(mark));
  const name = document.createElement("span");
  name.className = "clan-line-name";
  name.textContent = myClan.name;
  const rank = document.createElement("span");
  rank.className = "clan-line-rank";
  rank.textContent = myClan.rank_title || "";
  line.append(name, rank);
}

/** Служба под местоположением: значок, служба и должность.

    У мафии такая строка есть с самого начала, и служивому она нужна
    ровно затем же: должность — это не запись в анкете, а то, кем боец
    в городе ходит. */
function paintDutyLine() {
  const line = el("hero-duty-line");
  if (!line) return;
  line.classList.toggle("hidden", !myService);
  line.textContent = "";
  if (!myService) return;
  serviceMarks(myService).forEach((mark) => line.appendChild(mark));
  const name = document.createElement("span");
  name.className = "clan-line-name";
  name.textContent = myService.title;
  const post = document.createElement("span");
  post.className = "clan-line-rank";
  post.textContent = myService.rank_title || "";
  line.append(name, post);
}

const INTERIOR_SCREENS = [
  "club", "shop", "magic", "workshop", "hospital", "insurance", "gym", "bank",
  "hr", "work", "school", "police", "mafia", "flats", "post", "tavern", "study",
  "trade", "house", "prison", "arena", "cars", "dorm", "charge",
  "dojo", "barber", "wash", "court",
  // Казино — один дом на два экрана: игорный зал и рейд. Вид изнутри
  // у него один и тот же, и висеть он должен на обоих: иначе, перейдя
  // кнопкой из зала в рейд, боец выходит будто из другого здания
  "casino",
];

// Виды, которые не доехали. Помнить их приходится: карточка
// перерисовывается сама по себе — по сердцебиению, после боя, при
// возврате из чата, — а браузер второй раз за упавшую картинку не
// возьмётся. Без этого списка рамка после первой же перерисовки
// возвращалась бы пустой полосой и висела так до конца сеанса
const brokenInteriors = new Set();

function paintInterior() {
  const place = myPlace || {};
  // В пути боец ни в старом доме, ни в новом: вида изнутри у него нет.
  // Оставить картинку прежнего дома значило бы показать его там, где
  // его уже нет
  const src = place.seconds_left ? "" : place.interior || "";
  const show = Boolean(src) && !brokenInteriors.has(src);
  INTERIOR_SCREENS.forEach((screen) => {
    const box = el(screen + "-interior");
    const pic = el(screen + "-pic");
    if (!box || !pic) return;
    // Справочная клуба — не дом: в неё не входили, и вида изнутри у неё
    // нет. Правило живёт здесь, а не в отрисовке разделов: там оно
    // только прятало картинку и не возвращало её, когда боец заходил в
    // само здание, — и интерьер пропадал до следующей отрисовки карточки
    const mine = screen !== "club" || clubHouse !== "info";
    box.classList.toggle("hidden", !show || !mine);
    if (!show || !mine) return;
    pic.alt = place.title || "";
    // Тот же адрес заново не грузим: перерисовка идёт на каждой карточке,
    // а картинка тяжёлая
    if (pic.getAttribute("src") !== src) pic.src = src;
  });
  // Кнопка работы висит на виде изнутри, а он только что мог появиться
  // или исчезнуть: без этой строки она оставалась бы в шапке до
  // следующей смены экрана — или висела бы на убранной картинке
  paintWorkEntry(lastTab);
}

// Файл не доехал — убираем рамку целиком: пустая полоса под заголовком
// хуже, чем её отсутствие. Дом со своей картинкой при этом не страдает:
// в списке павших лежат адреса, а не экраны
function watchInteriors() {
  INTERIOR_SCREENS.forEach((screen) => {
    const pic = el(screen + "-pic");
    if (!pic) return;
    pic.addEventListener("error", () => {
      brokenInteriors.add(pic.getAttribute("src"));
      paintInterior();
    });
  });
}

function paintCity(card) {
  if (card.is_self) myPlace = card.place || null;
  paintInterior();
  // Вышли из рейдового дома — рейд закрывается сам: держать его
  // открытым значит показывать то, во что с улицы всё равно не пустят
  if (!inRaidHouse() && RAID_HOUSES.includes(clubHouse)) {
    // Падаем в справочную, а не в клуб: боец вышел на улицу, и экран,
    // ни к какому месту не привязанный, — единственный, который там не
    // соврёт запиской «бои тут недоступны»
    clubHouse = "info";
    clubSection = "players";
    if (lastTab === "club") pickClubSection("players");
  }
  // Строка под куклой: город и дом, в котором боец стоит. В пути дом
  // сменяется дорогой — иначе выходит, что он одновременно и там, и там
  const place = card.place || {};
  const line = place.seconds_left
    ? "🚶 В пути до дома «" + place.going_to + "» — " + place.seconds_left + " сек"
    : card.city + (place.title ? " · 📍 " + place.title : "");
  ["city", "hero-city"].forEach((id) => {
    el(id).textContent = line;
    el(id).classList.toggle("on-road", Boolean(place.seconds_left));
  });
}

function fail(message) {
  // Запуск сорвался: всё, что ждало конца заставки, отменяется. Окно
  // награды поверх сообщения об ошибке обещало бы игру, которой нет
  launchBroken = true;
  afterLoaderWaits.length = 0;
  // Отказ тоже ждёт своих двух секунд: иначе картина моргнула бы и
  // сменилась ошибкой, и человек не понял бы, что это было
  hideLoader();
  const box = el("error");
  box.querySelector(".error-text").textContent = message;
  box.classList.remove("hidden");
}

// Куда просили открыть приложение. Объявление в чате ведёт сюда же:
// «ring» — бои, «raid» — подвал, «shop» — лавка. Номер бойца в этом же
// месте означает чужую карточку, поэтому экраны названы словами.
const SCREEN_PARAMS = {
  shop: () => showTab("shop"),
  ring: () => {
    // Зовут на ринг — значит, в здание клуба, а не в справочную: драться
    // можно там, где стоишь. Не в клубе — увидит записку об этом
    openClub();
    pickClubSection("fights");
  },
  raid: () => {
    // Из чата зовут в рейд — но выйти можно только из своего дома:
    // казино или стадиона. Кто не там, попадает на карту: пусть дойдёт
    if (inRaidHouse()) openRaidHouse(myPlace && myPlace.code);
    else showTab("map");
  },
};

function wantedScreen() {
  const params = new URLSearchParams(window.location.search);
  const asked =
    params.get("view") ||
    params.get("tgWebAppStartParam") ||
    (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) ||
    "";
  return Object.prototype.hasOwnProperty.call(SCREEN_PARAMS, asked) ? asked : "";
}

async function load() {
  const initData = tg ? tg.initData : "";
  const params = new URLSearchParams(window.location.search);
  const target = params.get("user_id") || params.get("tgWebAppStartParam") || "";
  const url = "api/card" + (target ? "?user_id=" + encodeURIComponent(target) : "");
  try {
    const response = await fetch(url, {
      headers: { "X-Telegram-Init-Data": initData || "" },
    });
    if (response.status === 404) {
      const body = await response.json();
      fail(body.message || "Бойца не нашли.");
      return;
    }
    if (!response.ok) {
      fail("Карточка открывается только из Telegram.");
      return;
    }
    const card = await response.json();
    render(card);
    showInvites(card.invites);
    // Бюллетень приезжает с карточкой: при входе в игру во время
    // голосования лист встаёт поверх любого экрана сам
    setBallot(card.ballot);
    const screen = wantedScreen();
    if (card.is_self && screen) SCREEN_PARAMS[screen]();
  } catch (error) {
    console.error("card load failed", error);
    reportOops(error, "загрузка карточки");
    fail("Не получилось загрузить карточку. Попробуй ещё раз.");
  }
}

el("hero-avatar").addEventListener("click", () => {
  if (!el("hero-avatar").classList.contains("clickable")) return;
  haptic((feedback) => feedback.selectionChanged());
  openLooks();
});
// Бармен на картинке — кнопка: с него и начинается разговор
el("tavern-npc").addEventListener("click", () => {
  haptic((feedback) => feedback.selectionChanged());
  barTalking = true;
  if (barData) renderBar(barData);
  else loadBar();
});
el("sheet-close").addEventListener("click", closeSheet);
el("sheet-back").addEventListener("click", closeSheet);
// Имя клана под местоположением открывает состав семьи
el("hero-clan-line").addEventListener("click", openClanSheet);
// Выход на карту есть в каждом доме: боец пришёл сюда ногами и уходит
// так же. Нижняя панель ведёт в клуб, в рюкзак и в карточку — то есть
// куда угодно, кроме того места, откуда он в этот дом зашёл
[
  "house", "hospital", "trade", "insurance", "gym", "bank", "hr", "work",
  "school", "police", "mafia", "flats", "post", "tavern", "study",
  "crowd", "elections", "shop", "magic", "prison", "arena", "cars", "dorm",
  "charge", "dojo", "barber", "wash", "court", "blackout", "casino",
  "workshop", "club",
].forEach((screen) => {
  el(screen + "-back").addEventListener("click", () => showTab("map"));
});
// Война — исключение: в неё заходят из дома, и возвращает она туда же
el("turf-back").addEventListener("click", () => showTab(turfFrom));
// Счётчик соседей в углу карты: нажал — открылся список дома
el("map-crowd").addEventListener("click", () => showTab("crowd"));
// Значок машин ведёт в ключи: оставленная машина лежит там же, где
// своя, — под куклой бойца, и там же её забирают
el("map-cars").addEventListener("click", () => carsHereSheet());
// Плашка выборов: нажал — бюллетень открылся снова
el("vote-chip").addEventListener("click", () => openBallot());
startVoteClock();
watchInteriors();

// Раздачу очков открывает кнопка под характеристиками
el("hero-up").addEventListener("click", openUpgrade);
Object.entries(MASTERY_POOLS).forEach(([pool, how]) => {
  el(how.button).addEventListener("click", () => openMastery(pool));
});

// Нарисованные иконки подменяют эмодзи, если приехали
dressTabs();
// Подложка справочной — туда же: приедет, покажем
dressClub();
// Панель могла стать выше: пересчитываем отступ страницы под неё
window.addEventListener("resize", fitBar);

// Кнопок на панели меньше, чем экранов: лавки открываются с карты
TABS.forEach((tab) => {
  el("tab-" + tab).addEventListener("click", () => {
    // Казино открывает только его дверь. Кнопка внизу — всегда клуб,
    // даже если боец стоит в казино и только что смотрел рейд
    // Кнопка внизу ведёт в справочную, а не в клуб: драться идут
    // ногами, в здание на карте
    if (tab === "club") clubHouse = "info";
    showTab(tab);
  });
});
el("topup-back").addEventListener("click", () => showTab(lastTab));

// Рейтинг листается страницами по полсотни: стрелки под списком
el("club-prev").addEventListener("click", () => loadClub(clubPage - 1));
el("club-next").addEventListener("click", () => loadClub(clubPage + 1));
// Отбор по уровню: выбрали — спрашиваем с первой страницы. Оставаться
// на третьей после отбора незачем: в урезанном списке её может не быть
el("club-level").addEventListener("change", (event) => {
  clubLevel = Number(event.target.value) || 0;
  loadClub(1);
});

el("ladder-prev").addEventListener("click", () => loadLadder(ladderPage - 1));
el("ladder-next").addEventListener("click", () => loadLadder(ladderPage + 1));
el("ladder-again").addEventListener("click", () => loadLadder(ladderPage));

// Поиск бойца для статистики: набрал — через четверть секунды спросили
el("stats-seek").addEventListener("input", (event) =>
  seekPlayers(event.target.value)
);
el("stats-mine").addEventListener("click", () => {
  el("stats-seek").value = "";
  showFound(null);
  loadHistory(null);
});

// Промокод в «Элите»: кнопка и Enter в поле — одно и то же действие.
// Подсказку возвращаем, как только боец начал править код: прежний
// отказ про прежнее слово рядом с новым читается как отказ про новое
el("promo-go").addEventListener("click", () => sendPromo());
el("promo-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    sendPromo();
  }
});
el("promo-input").addEventListener("input", () => promoSay(PROMO_HINT, ""));

// Мастерская: слоты открывают выбор, кнопка запускает модификацию
el("master-item").addEventListener("click", () => {
  masterPicking = masterPicking === "item" ? "" : "item";
  if (workshopData) renderWorkshop(workshopData);
});
el("master-mod").addEventListener("click", () => {
  masterPicking = masterPicking === "mod" ? "" : "mod";
  if (workshopData) renderWorkshop(workshopData);
});
el("master-go").addEventListener("click", runMaster);

if (tg) {
  tg.ready();
  tg.expand();
  if (tg.colorScheme === "dark") document.body.classList.add("dark");
  if (tg.onEvent) {
    tg.onEvent("themeChanged", () => {
      document.body.classList.toggle("dark", tg.colorScheme === "dark");
    });
  }
}

// Вернулись в приложение из чата — сверяемся с базой: пока нас не было,
// боец мог подраться и взять уровень
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) catchUp();
  // А уходя — встаём из-за стола: закрытое приложение за столом не
  // сидит. `pagehide` на телефоне приходит не всегда, `visibilitychange`
  // приходит всегда; обе двери ведут в одно место, и повторный уход
  // сервер отличает по тому, что вставать уже неоткуда
  else leaveCasinoTable();
});
window.addEventListener("pagehide", leaveCasinoTable);
window.addEventListener("focus", catchUp);
setInterval(catchUp, CARD_HEARTBEAT);

load();

// ---------- казино ----------
//
// Четыре стола на четыре места. Как и рейд, казино целиком живёт на
// сервере: время, деньги, колода и исходы — его. Экран показывает
// снимок и шлёт кнопки; он не закрывает приём, не решает, чей ход, и
// не знает, что выпало, пока ему не скажут.
//
// Анимация ничего не меняет. Карман рулетки и грани костей известны до
// первого кадра — кадры только показывают уже решённое. Поэтому
// вернувшийся из фона не доигрывает пропущенное: он спрашивает снимок
// и видит текущую фазу, а при готовом расчёте — сразу конечный кадр.

let casinoData = null;
let casinoPoll = null;
let casinoTicker = null;
let casinoAt = 0; // стол, который смотрим; 0 — лобби
let casinoStake = 0; // выбранный номинал фишки
// Набранное в поле своей ставки. Живёт отдельно от самой ставки: экран
// казино перерисовывает себя каждые полсекунды, и число, лежащее только
// в поле, стиралось бы на полуслове
let casinoOwnTyped = "";
let casinoPick = ""; // выбранный исход в костях
let casinoGrid = false; // открыта ли сетка чисел рулетки
let casinoShown = ""; // что уже нарисовано: партия и фаза
let casinoSpun = 0; // для какой партии крутили колесо
let casinoRolled = 0; // для какой партии бросали кости
let casinoSum = ""; // что набрано в кассе
let casinoField = null; // выбранное поле рулетки: {spot, pick}
let casinoDrift = 0; // на сколько часы телефона отстают от серверных

// Пока идёт партия, спрашиваем часто: секунды тут видны. В ожидании
// реже — стол, за которым никого, никуда не спешит
const CASINO_POLL_LIVE = 1000;
const CASINO_POLL_IDLE = 4000;
const CASINO_LIVE = ["accept", "play", "turns", "dealer", "done"];

function openCasino() {
  casinoAt = 0;
  showTab("casino");
}

function watchCasino() {
  if (!casinoPoll) casinoPoll = setInterval(loadCasino, CASINO_POLL_LIVE);
  if (!casinoTicker) casinoTicker = setInterval(paintCasinoClock, 250);
}

// Встать из-за стола, уходя. Спрашиваем только когда и правда сидели:
// иначе каждая смена вкладки будила бы сервер впустую
let casinoSeated = false;

function leaveCasinoTable() {
  if (!casinoSeated) return;
  casinoSeated = false;
  casinoAt = 0;
  // Ответ нам уже не нужен: экран другой. А вот `keepalive` нужен —
  // без него закрытие мини-аппа обрывает запрос на полпути
  fetch("api/casino", {
    method: "POST",
    keepalive: true,
    headers: {
      "Content-Type": "application/json",
      "X-Telegram-Init-Data": (tg && tg.initData) || "",
    },
    body: JSON.stringify({ action: "leave", command: stamp() }),
  }).catch(() => {});
}

function stopWatchingCasino() {
  if (casinoPoll) clearInterval(casinoPoll);
  if (casinoTicker) clearInterval(casinoTicker);
  casinoPoll = null;
  casinoTicker = null;
  casinoShown = "";
}

async function loadCasino() {
  try {
    const where = casinoAt ? "?table=" + casinoAt : "";
    const response = await fetch("api/casino" + where, {
      headers: { "X-Telegram-Init-Data": (tg && tg.initData) || "" },
    });
    if (!response.ok) throw new Error("Казино не отвечает.");
    renderCasino(await response.json());
  } catch (error) {
    el("casino-note").textContent = error.message;
  }
}

async function casinoAct(payload) {
  try {
    // Ключ команды у каждого нажатия свой: повторный запрос с тем же
    // ключом сервер посчитает тем же нажатием, а не второй ставкой
    const body = { ...payload, command: payload.command || stamp() };
    const data = await post("api/casino", body);
    haptic((feedback) => feedback.impactOccurred("light"));
    if (data.table) casinoAt = data.table.id;
    if (payload.action === "leave") casinoAt = 0;
    // Ролл, выдача и сдача — дела карусели: с неё и не уходим
    if (["roll", "take", "sell"].indexOf(payload.action) >= 0) {
      casinoDrawOpen = true;
    }
    renderCasino(data);
  } catch (error) {
    el("casino-note").textContent = error.message;
    haptic((feedback) => feedback.notificationOccurred("error"));
  }
}

// Чем снимок отличается от прошлого. Всё, от чего зависит картинка, и
// ничего больше: по этой строке экран решает, перерисовывать ли себя.
//
// Это не ускорение. Опрос идёт раз в секунду, и перерисовка создавала
// новые `<img>` обложек — каждая секунда начиналась с пустого места,
// и картинки моргали. Часы при этом идут своим чередом: их двигает
// полоса, а не перерисовка
function casinoShot(data) {
  const table = data.table;
  const purse = JSON.stringify(data.wallet || {}) + ":" + (data.credits || 0);
  if (!table) {
    const draw = data.draw || {};
    const mine = draw.prize
      ? draw.prize.code + ":" + draw.prize.ready : "нет";
    if (casinoDrawOpen) {
      // Лента в подпись не входит: она постоянная. А вот «крутится ли
      // барабан» входит — иначе остановку было бы нечем показать:
      // время вышло, а в ответе сервера от этого не меняется ничего
      return "draw:" + purse + ":" + mine
        + ":" + casinoDrawSpinning(draw) + ":" + draw.open;
    }
    const shut = data.lobby ? String(data.lobby.open) : "";
    // Фазы столов тут нет умышленно. Лобби её и не показывает —
    // только занятость и кнопку, — а меняется она у четырёх игр
    // каждые полминуты, и экран перерисовывался почти постоянно
    const lobby = shut + (data.lobby && data.lobby.games ? data.lobby.games : [])
      .map((one) => one.code + one.tables.map(
        (row) => row.id + ":" + row.taken + ":" + row.mine
      ).join(","))
      .join("|");
    return "lobby:" + purse + ":" + lobby;
  }
  return [
    "table", table.id, table.round, table.phase, table.until, table.turn,
    table.again, purse, data.said || "",
    JSON.stringify(table.seats), JSON.stringify(table.result),
    JSON.stringify(table.last),
  ].join(":");
}

// Картинки казино: один и тот же `<img>` на один и тот же адрес.
//
// Перерисовка создавала обложки заново, и браузер начинал каждую с
// пустого места — картинки моргали, как будто экран обновился. Адрес
// при этом не менялся ни разу. Тут они и живут: узел переставляется в
// новое дерево уже загруженным и рисуется сразу.
//
// Один адрес может стоять на экране дважды — лента кладёт товар по
// кругу, — поэтому на адрес держится не узел, а стопка узлов, и
// каждая перерисовка начинает разбирать её с начала.
const casinoPics = new Map(); // адрес → уже созданные узлы
let casinoPicTaken = new Map(); // адрес → сколько отдано в этот раз

function casinoPicReset() {
  casinoPicTaken = new Map();
}

function casinoPic(src, cls) {
  const taken = casinoPicTaken.get(src) || 0;
  casinoPicTaken.set(src, taken + 1);
  let stack = casinoPics.get(src);
  if (!stack) {
    stack = [];
    casinoPics.set(src, stack);
  }
  let pic = stack[taken];
  if (!pic) {
    pic = document.createElement("img");
    pic.loading = "lazy";
    pic.alt = "";
    // Не загрузилась — помечаем узел, а не выбрасываем: выброшенный
    // создался бы заново на следующей перерисовке, и так по кругу
    pic.onerror = () => { pic.dataset.gone = "1"; };
    pic.src = src;
    stack[taken] = pic;
  }
  if (pic.dataset.gone) return null;
  pic.className = cls || "";
  return pic;
}

function renderCasino(data, force) {
  casinoData = data;
  if (data.chip) casinoChip = data.chip;
  // Сдвиг часов — на каждом снимке: карусель встаёт по серверному
  // времени, а у стола его считали только при сборке часов, и на
  // экране барабана он оставался от прошлого стола или нулём
  if (data.now) casinoDrift = data.now * 1000 - Date.now();
  casinoSeated = !!data.seated;
  // Ответ догнал нас уже на другом экране — рисовать нечего. Иначе он
  // снимал кнопку «Рейд» с чужой шапки, и вернуться в зал было нечем
  if (el("casino").classList.contains("hidden")) return;
  // Пока человек набирает сумму, экран не трогаем. Опрос идёт раз в
  // секунду, и каждая перерисовка выбрасывала бы поле из-под пальца
  // вместе с клавиатурой — набрать сумму было нельзя вовсе
  if (casinoTyping()) {
    paintCasinoPurse(data);
    return;
  }
  const shot = casinoShot(data);
  if (!force && shot === casinoShown) {
    paintCasinoPurse(data);
    return;
  }
  casinoShown = shot;
  if (data.card) render(data.card, true);
  el("casino-note").textContent = data.said || "";
  paintCasinoPurse(data);

  const body = el("casino-body");
  body.textContent = "";
  casinoPicReset();
  if (data.table) {
    el("casino-title").textContent =
      data.table.emoji + " " + data.table.title;
    // За столом рейду не место: идёт партия, и кнопка «в подвал» рядом
    // со ставкой — это приглашение уйти посреди неё. Убираем её только
    // со своего экрана: чужие шапки этот ответ не касаются, а ответ
    // запросто приходит уже после ухода с экрана
    el("casino").querySelectorAll(".raid-entry").forEach((one) => one.remove());
    body.appendChild(casinoTableBox(data, data.table));
    // Полосу закрашиваем сразу, а не через четверть секунды: до
    // первого тика она была бы пустой, и круг выглядел бы только что
    // начавшимся
    paintCasinoClock();
    return;
  }
  // А в лобби — место: казино и рейд живут в одном доме
  paintRaidEntry("casino");
  if (casinoDrawOpen && data.draw) {
    el("casino-title").textContent = "🎡 " + data.draw.title;
    body.appendChild(casinoDrawBox(data));
    // Лента уже в документе — довести её до места можно только тут:
    // раньше мерить было нечего
    casinoBeltPaint(performance.now(), false);
    return;
  }
  el("casino-title").textContent = "🎰 Казино";
  body.appendChild(casinoCashierBox(data));
  // Ночью залы закрыты. Кассу при этом не запираем: фишки — деньги
  // игрока, и сдать их он вправе в любой час
  if (data.lobby && data.lobby.open === false) {
    const shut = document.createElement("p");
    shut.className = "casino-shut";
    shut.textContent = data.lobby.shut || "Казино закрыто.";
    body.appendChild(shut);
    return;
  }
  if (data.lobby && data.lobby.draw) {
    body.appendChild(casinoDrawCard(data.lobby.draw));
  }
  (data.lobby && data.lobby.games ? data.lobby.games : []).forEach((one) => {
    body.appendChild(casinoGameBox(one));
  });
}

// ---------- касса ----------

// В поле кассы сейчас пишут? Тогда перерисовка подождёт
function casinoTyping() {
  const live = document.activeElement;
  return !!live && live.id === "casino-sum";
}

// Кошелёк красится на каждый опрос, а не на перерисовку: он рядом с
// часами и меняется чаще экрана. Поэтому и строка, и значок тут свои —
// в стопку перерисовки они не идут, иначе та росла бы каждую секунду
let casinoPurseSaid = "";
let casinoPurseCoin = null;

function paintCasinoPurse(data) {
  const purse = (data.wallet && data.wallet.chips) || 0;
  const held = (data.wallet && data.wallet.reserved) || 0;
  const said = purse + (held ? " (+" + held + " в игре)" : "");
  if (said === casinoPurseSaid) return;
  casinoPurseSaid = said;

  const box = el("casino-purse");
  box.textContent = "";
  if (casinoChip) {
    if (!casinoPurseCoin || casinoPurseCoin.dataset.src !== casinoChip) {
      casinoPurseCoin = document.createElement("img");
      casinoPurseCoin.className = "chip-coin";
      casinoPurseCoin.alt = "";
      casinoPurseCoin.dataset.src = casinoChip;
      casinoPurseCoin.src = casinoChip;
    }
    box.appendChild(casinoPurseCoin);
  }
  box.appendChild(document.createTextNode(
    (casinoChip ? " " : "🎟 ") + said
  ));
}

// Значок жетона. Адрес приходит с сервера: картинки живут в бакете, и
// знать про него экрану незачем
let casinoChip = "";

function casinoChipIcon() {
  if (!casinoChip) return null;
  return casinoPic(casinoChip, "chip-coin");
}

function casinoCashierBox(data) {
  const box = document.createElement("section");
  box.className = "casino-cashier";

  const said = document.createElement("div");
  said.style.flex = "1 1 100%";
  said.innerHTML =
    "Фишка и кредит равны: меняем один к одному в обе стороны, без комиссии.";
  box.appendChild(said);

  const sum = document.createElement("input");
  sum.id = "casino-sum";
  sum.type = "number";
  sum.min = "1";
  sum.inputMode = "numeric";
  sum.placeholder = "сколько";
  sum.value = casinoSum;
  // Набранное помним сами: перерисовка переживает уход с экрана, а
  // набранное число — нет, и вводить его пришлось бы заново
  sum.addEventListener("input", () => {
    casinoSum = sum.value;
  });
  box.appendChild(sum);

  const take = (kind) => {
    const amount = parseInt(casinoSum || sum.value, 10);
    if (!amount || amount <= 0) {
      el("casino-note").textContent = "Сколько менять?";
      return;
    }
    casinoAct({ action: "exchange", kind, amount });
  };
  box.appendChild(button("Купить фишки", { onClick: () => take("buy") }));
  box.appendChild(
    button("Сдать фишки", { secondary: true, onClick: () => take("sell") })
  );

  const note = document.createElement("div");
  note.style.flex = "1 1 100%";
  note.className = "casino-phase";
  note.textContent =
    "На руках " + (data.credits || 0) + " 💰 и "
    + ((data.wallet && data.wallet.chips) || 0) + " фишек.";
  box.appendChild(note);
  return box;
}

// ---------- лобби ----------

function casinoGameBox(one) {
  const box = document.createElement("section");
  box.className = "casino-game";

  const top = document.createElement("div");
  top.className = "casino-game-head";
  if (one.cover) {
    const pic = casinoPic(one.cover, "casino-cover");
    if (pic) top.appendChild(pic);
  }
  const words = document.createElement("div");
  const head = document.createElement("h3");
  head.textContent = one.emoji + " " + one.title;
  const about = document.createElement("p");
  about.className = "casino-about";
  about.textContent =
    one.about + " Ставка " + one.least + "–" + one.most
    + (one.step > 1 ? ", кратно " + one.step : "") + ".";
  const tables = document.createElement("div");
  tables.className = "casino-tables";
  (one.tables || []).forEach((table) => {
    tables.appendChild(casinoTableRow(one, table));
  });
  // Занятость и кнопка стоят в той же колонке, что название: столбец
  // под обложкой разваливал карточку на две не связанные половины
  words.append(head, about, tables);
  top.appendChild(words);
  box.appendChild(top);
  return box;
}

// Строка стола: занятость и кнопка, больше ничего. Номер стола
// человеку не говорит ничего — столы безымянные и заводятся по мере
// надобности, — а фаза меняется каждую минуту и за ней не уследить
function casinoTableRow(game, table) {
  const row = document.createElement("div");
  row.className = "casino-table-row";

  const seats = document.createElement("span");
  seats.className = "casino-taken";
  seats.textContent = table.taken + "/" + table.seats;
  seats.style.flex = "1";
  row.appendChild(seats);

  if (table.mine) {
    row.appendChild(button("Вернуться", {
      onClick: () => {
        casinoAt = table.id;
        loadCasino();
      },
    }));
    return row;
  }
  const free = table.taken < table.seats;
  row.appendChild(button(free ? "Сесть" : "Занято", {
    disabled: !free,
    hint: "За столом четыре места, и все заняты. Рядом есть другой стол.",
    onClick: () => casinoAct({
      action: "sit", table: table.id, seat: casinoFreeSeat(table),
    }),
  }));
  return row;
}

// Какое место предложить: первое свободное. Если его займут раньше,
// сервер откажет — и это правильный ответ, а не ошибка экрана
function casinoFreeSeat(table) {
  return (table.free && table.free[0]) || table.taken + 1;
}

// ---------- стол ----------

function casinoTableBox(data, table) {
  const box = document.createElement("section");
  box.className = "casino " + table.game;

  const felt = document.createElement("div");
  felt.className = "casino-felt";
  felt.appendChild(casinoSeatsRow(table));
  felt.appendChild(casinoMiddleBox(data, table));
  felt.appendChild(casinoMineLine(table));
  box.appendChild(felt);

  box.appendChild(casinoControlsBox(data, table));
  return box;
}

function casinoSeatsRow(table) {
  const row = document.createElement("div");
  row.className = "casino-seats";
  (table.seats || []).forEach((seat) => {
    row.appendChild(casinoSeatCard(table, seat));
  });
  return row;
}

function casinoSeatCard(table, seat) {
  const card = document.createElement("div");
  card.className = "casino-seat"
    + (seat.empty ? " empty" : "")
    + (seat.me ? " me" : "")
    + (seat.turn ? " turn" : "");
  if (seat.empty) {
    const face = document.createElement("div");
    face.className = "casino-seat-face";
    face.textContent = "➕";
    const name = document.createElement("div");
    name.className = "casino-seat-name";
    name.textContent = "Место " + seat.seat;
    card.append(face, name);
    card.addEventListener("click", () => {
      if (!table.mine) {
        casinoAct({ action: "sit", table: table.id, seat: Number(seat.seat) });
      }
    });
    return card;
  }
  const face = document.createElement("div");
  face.className = "casino-seat-face";
  face.textContent = seat.avatar || "🥊";
  const name = document.createElement("div");
  name.className = "casino-seat-name";
  name.textContent = seat.me ? "Вы" : seat.name;
  card.append(face, name);

  // У соседей видно статус и число карт; свои карты — целиком
  if (table.game === "blackjack" || table.game === "highcard") {
    const cards = document.createElement("div");
    cards.className = "casino-cards";
    if (seat.cards && seat.cards.length) {
      seat.cards.forEach((one) => cards.appendChild(casinoCardFace(one, true)));
    } else {
      for (let i = 0; i < (seat.count || 0); i += 1) {
        cards.appendChild(casinoCardBack(true));
      }
    }
    card.appendChild(cards);
    if (seat.total) {
      const sum = document.createElement("div");
      sum.className = "casino-seat-sum";
      sum.textContent = seat.total + (seat.soft ? " мягк." : "");
      card.appendChild(sum);
    }
  }
  const says = casinoSeatStatus(table, seat);
  if (says) {
    const line = document.createElement("div");
    line.className = "casino-seat-bet";
    line.textContent = says;
    card.appendChild(line);
  }
  if (seat.said) {
    const said = document.createElement("div");
    said.className = "casino-seat-said";
    said.textContent = seat.said;
    card.appendChild(said);
  }
  return card;
}

// Статус дублируется текстом, а не только рамкой: цветная рамка на
// солнце не читается, да и значок без подписи каждый понимает по-своему
function casinoSeatStatus(table, seat) {
  if (seat.turn) return "Ходит";
  if (seat.gone) return "Ушёл";
  if (table.game === "highcard") {
    return seat.ready ? "В игре · " + seat.bet : "Ожидает";
  }
  if (seat.bet) {
    if (table.game === "blackjack") return "Ставка " + seat.bet;
    return (seat.pick ? casinoPickTitle(seat.pick) + " · " : "") + seat.bet;
  }
  if (table.phase === "accept") return "Выбирает";
  return seat.stood ? "Пас" : "Ожидает";
}

const CASINO_PICKS = {
  under: "Меньше 7",
  seven: "Ровно 7",
  over: "Больше 7",
};

function casinoPickTitle(code) {
  return CASINO_PICKS[code] || code;
}

// ---------- середина стола ----------

function casinoMiddleBox(data, table) {
  const box = document.createElement("div");
  box.className = "casino-middle";
  if (table.game === "dice") casinoDiceStage(box, table);
  else if (table.game === "roulette") casinoWheelStage(box, data, table);
  else if (table.game === "highcard") casinoPotStage(box, table);
  else casinoDealerStage(box, table);

  box.appendChild(casinoClockBox(table));
  return box;
}

// Ожидание показывается полосой, а не секундами. Цифра требует
// доверия к часам, а часы телефона и сервера расходятся — от этого
// она и дёргалась. Полоса говорит то же самое и не спорит с
// арифметикой: видно, сколько осталось, и не видно, на сколько
// разошлись часы
function casinoClockBox(table) {
  const box = document.createElement("div");
  box.className = "casino-wait";

  const said = document.createElement("div");
  said.className = "casino-clock";
  said.id = "casino-clock";
  said.textContent = table.phase_title;
  box.appendChild(said);

  const bar = document.createElement("div");
  bar.className = "casino-bar";
  bar.id = "casino-bar";
  bar.dataset.since = table.since || 0;
  bar.dataset.until = table.until || 0;
  // Сдвиг часов считаем один раз на снимок: сервер прислал своё
  // «сейчас», и дальше отсчёт идёт от него, а не от часов телефона
  casinoDrift = (table.now || 0) * 1000 - Date.now();
  bar.appendChild(document.createElement("span"));
  box.appendChild(bar);
  return box;
}

function paintCasinoClock() {
  const bar = el("casino-bar");
  if (!bar) return;
  const since = Number(bar.dataset.since || 0);
  const until = Number(bar.dataset.until || 0);
  const fill = bar.firstChild;
  if (!until || until <= since) {
    fill.style.width = "0%";
    return;
  }
  const now = (Date.now() + casinoDrift) / 1000;
  const part = Math.min(1, Math.max(0, (now - since) / (until - since)));
  fill.style.width = (part * 100).toFixed(1) + "%";
}

// ---------- кости ----------

function casinoDiceStage(box, table) {
  const tray = document.createElement("div");
  tray.className = "casino-tray";
  // Пока партия идёт — её кости, в приёме — кости прошлой партии:
  // стол не должен стоять пустым, пока собираются следующие ставки
  const showing = table.result || (table.last && table.last.result) || null;
  const dice = (showing && showing.dice) || [0, 0];
  const rolling = table.phase === "play" && casinoRolled !== table.round;
  if (rolling) casinoRolled = table.round;
  tray.appendChild(casinoDieBox(dice[0], "first", rolling));
  tray.appendChild(casinoDieBox(dice[1], "second", rolling));
  box.appendChild(tray);

  if (showing && showing.dice) {
    const shout = document.createElement("div");
    shout.className = "casino-shout";
    // Сумма называется только после остановки костей: иначе исход
    // виден раньше, чем он «выпал», и бросок перестаёт быть броском
    shout.textContent = table.phase === "play"
      ? "…"
      : dice[0] + " + " + dice[1] + " = " + showing.sum + " · " + showing.title;
    box.appendChild(shout);
  }
}

// Точки грани строятся из одного кружка по шаблону — так же, как
// просит ведомость медиа: один элемент, шесть раскладок
const CASINO_PIPS = {
  1: [4],
  2: [0, 8],
  3: [0, 4, 8],
  4: [0, 2, 6, 8],
  5: [0, 2, 4, 6, 8],
  6: [0, 2, 3, 5, 6, 8],
};

function casinoDieBox(value, side, rolling) {
  const die = document.createElement("div");
  die.className = "casino-die " + side + (rolling ? " rolling" : "");
  die.style.setProperty("--from", side === "first" ? "-140px" : "140px");
  const spots = CASINO_PIPS[value] || [];
  for (let cell = 0; cell < 9; cell += 1) {
    const dot = document.createElement("i");
    if (spots.indexOf(cell) < 0) dot.style.visibility = "hidden";
    die.appendChild(dot);
  }
  return die;
}

// ---------- рулетка ----------

function casinoWheelStage(box, data, table) {
  const wheel = document.createElement("div");
  wheel.className = "casino-wheel";
  const disc = document.createElement("canvas");
  disc.width = 464;
  disc.height = 464;
  disc.id = "casino-disc";
  const ball = document.createElement("canvas");
  ball.width = 464;
  ball.height = 464;
  ball.id = "casino-ball";
  wheel.append(disc, ball);
  box.appendChild(wheel);

  const result = table.result || (table.last && table.last.result);
  const shout = document.createElement("div");
  shout.className = "casino-shout";
  shout.textContent = result && table.phase !== "accept"
    ? result.title
    : (result ? "Было: " + result.title : "Ставки, господа");
  box.appendChild(shout);

  const order = data.wheel || [];
  const reds = data.reds || [];
  setTimeout(() => {
    casinoDrawWheel(disc, order, reds);
    const number = result ? result.number : -1;
    const spinning = table.phase === "play" && casinoSpun !== table.round;
    if (spinning) casinoSpun = table.round;
    casinoRunWheel(disc, ball, order, number, table, spinning);
  }, 0);
}

// Диск рисуется по кольцу с сервера, а не «число × шаг»: карманы на
// европейском колесе идут не по порядку, и шаг посадил бы шарик не
// туда, куда показывает подсветка
function casinoDrawWheel(canvas, order, reds) {
  const paint = canvas.getContext && canvas.getContext("2d");
  if (!paint || !order.length) return;
  const middle = canvas.width / 2;
  const edge = middle - CASINO_RIM;
  const step = (Math.PI * 2) / order.length;
  paint.clearRect(0, 0, canvas.width, canvas.height);
  order.forEach((number, index) => {
    const from = index * step - Math.PI / 2 - step / 2;
    paint.beginPath();
    paint.moveTo(middle, middle);
    paint.arc(middle, middle, edge, from, from + step);
    paint.closePath();
    paint.fillStyle = number === 0
      ? "#176b3a"
      : (reds.indexOf(number) >= 0 ? "#8d2230" : "#1b1f22");
    paint.fill();
    paint.strokeStyle = "rgba(198,164,105,0.5)";
    paint.lineWidth = 1;
    paint.stroke();

    paint.save();
    paint.translate(middle, middle);
    paint.rotate(from + step / 2);
    paint.fillStyle = "#f3efe6";
    paint.font = "bold 22px system-ui, sans-serif";
    paint.textAlign = "right";
    paint.textBaseline = "middle";
    paint.fillText(String(number), edge - 12, 0);
    paint.restore();
  });
  paint.beginPath();
  paint.arc(middle, middle, middle * 0.42, 0, Math.PI * 2);
  paint.fillStyle = "#2a2118";
  paint.fill();
  paint.strokeStyle = "#c6a469";
  paint.lineWidth = 4;
  paint.stroke();
}

// Сколько места оставлено над ободом: там стоит метка. Колесо от
// этого меньше, зато метка не лежит на цифрах — а раньше лежала, и
// закрывала как раз то число, ради которого на неё и смотрят
const CASINO_RIM = 34;

// Метка над ободом: под ней и останавливается выпавший карман. Без
// неё непонятно, какое из 37 чисел выпало, — а вся игра про это число
function casinoDrawMark(canvas) {
  const paint = canvas.getContext && canvas.getContext("2d");
  if (!paint) return;
  const middle = canvas.width / 2;
  paint.beginPath();
  paint.moveTo(middle, CASINO_RIM - 2);
  paint.lineTo(middle - 15, 2);
  paint.lineTo(middle + 15, 2);
  paint.closePath();
  paint.fillStyle = "#ffe9a8";
  paint.fill();
}

// Диск и шарик — два слоя: диск поворачивается к карману, шарик идёт
// навстречу и садится в него. Время берётся серверное, поэтому
// опоздавший видит не начало, а ту же секунду, что и все
// Две секунды колесо идёт ровно и быстро, три — тормозит до полной
// остановки. Так видно и сам бросок, и то, как шарик выбирает карман:
// одно плавное замедление от начала до конца читалось как «всё уже
// решено», а решено и правда всё — но зрителю об этом знать рано
const CASINO_FAST = 2000;
const CASINO_SLOW = 3000;
const CASINO_RUN = CASINO_FAST + CASINO_SLOW;
// Три оборота в секунду на разгоне
const CASINO_SPEED = 1080;

// Сколько градусов колесу ещё крутиться. На разгоне — ровно, дальше
// кубическим замедлением; скорость на стыке совпадает, и перелома
// движения не видно
function casinoLeft(age) {
  if (age >= CASINO_RUN) return 0;
  const tail = CASINO_SPEED * CASINO_SLOW / 3000;
  if (age <= CASINO_FAST) {
    return tail + CASINO_SPEED * (CASINO_FAST - age) / 1000;
  }
  const part = (age - CASINO_FAST) / CASINO_SLOW;
  return tail * Math.pow(1 - part, 3);
}

function casinoRunWheel(disc, ball, order, number, table, spinning) {
  const spot = order.indexOf(number);
  const step = 360 / (order.length || 37);
  const stop = spot >= 0 ? -spot * step : 0;
  const slow = window.matchMedia
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const started = (table.since || 0) * 1000;

  function frame() {
    const age = spinning && !slow
      ? Math.min(CASINO_RUN, Date.now() + casinoDrift - started)
      : CASINO_RUN;
    const left = casinoLeft(age);
    disc.style.transform = "rotate(" + (stop - left) + "deg)";
    casinoDrawBall(ball, age / CASINO_RUN, left, spot);
    casinoDrawMark(ball);
    if (age < CASINO_RUN) requestAnimationFrame(frame);
  }
  frame();
}

function casinoDrawBall(canvas, part, left, spot) {
  const paint = canvas.getContext && canvas.getContext("2d");
  if (!paint) return;
  const middle = canvas.width / 2;
  paint.clearRect(0, 0, canvas.width, canvas.height);
  if (spot < 0) return;
  // До 60% времени шарик идёт по внешней дорожке навстречу диску,
  // дальше переходит на внутренний радиус и садится в карман
  const outer = middle - CASINO_RIM - 14;
  const inner = middle * 0.62;
  const radius = part < 0.6 ? outer : outer + (inner - outer) * ((part - 0.6) / 0.4);
  // Карман приезжает наверх сам: диск повёрнут так, что выпавшее
  // число оказывается под меткой. Значит, и шарик садится наверх, а
  // не туда, где это число лежало на неподвижном колесе, — иначе он
  // показывает одно, а подпись говорит другое
  const seat = -Math.PI / 2;
  // Шарик идёт навстречу диску и встаёт вместе с ним: его путь — тот
  // же остаток, взятый с обратным знаком
  const angle = seat + (left * Math.PI) / 180 * 1.7;
  paint.beginPath();
  paint.arc(
    middle + Math.cos(angle) * radius,
    middle + Math.sin(angle) * radius,
    10, 0, Math.PI * 2
  );
  paint.fillStyle = "#f6f1e4";
  paint.fill();
  paint.strokeStyle = "rgba(0,0,0,0.35)";
  paint.stroke();
}

// ---------- старшая карта ----------

function casinoPotStage(box, table) {
  const result = table.result || {};
  const pot = document.createElement("div");
  pot.className = "casino-shout";
  pot.textContent = result.pot
    ? "Банк " + result.pot + " · победителю " + result.prize
    : "Банк собирается";
  box.appendChild(pot);

  if (result.rake) {
    const rake = document.createElement("div");
    rake.className = "casino-phase";
    rake.textContent = "Комиссия дома 5% — " + result.rake;
    box.appendChild(rake);
  }
  const mine = (table.seats || []).find((one) => one.me);
  if (mine && mine.cards && mine.cards.length) {
    const hand = document.createElement("div");
    hand.className = "casino-cards";
    hand.appendChild(casinoCardFace(mine.cards[mine.cards.length - 1], false));
    box.appendChild(hand);
  }
}

// ---------- блэкджек ----------

function casinoDealerStage(box, table) {
  const result = table.result || {};
  const hand = document.createElement("div");
  hand.className = "casino-hand";
  const title = document.createElement("div");
  title.className = "casino-hand-title";
  title.textContent = "Крупье"
    + (result.total ? " · " + result.total : "")
    + (result.bust ? " · перебор" : "")
    + (result.blackjack ? " · блэкджек" : "");
  hand.appendChild(title);

  const cards = document.createElement("div");
  cards.className = "casino-cards";
  if (result.dealer && result.dealer.length) {
    result.dealer.forEach((one) => cards.appendChild(casinoCardFace(one, false)));
  } else if (result.upcard) {
    cards.appendChild(casinoCardFace(result.upcard, false));
    cards.appendChild(casinoCardBack(false));
  }
  hand.appendChild(cards);
  box.appendChild(hand);

  const mine = (table.seats || []).find((one) => one.me);
  if (mine && mine.cards && mine.cards.length) {
    const my = document.createElement("div");
    my.className = "casino-hand";
    const mark = document.createElement("div");
    mark.className = "casino-hand-title";
    mark.textContent = "Ваша рука · " + mine.total + (mine.soft ? " мягк." : "");
    my.appendChild(mark);
    const row = document.createElement("div");
    row.className = "casino-cards";
    mine.cards.forEach((one) => row.appendChild(casinoCardFace(one, false)));
    my.appendChild(row);
    box.appendChild(my);
  }
}

// ---------- карты ----------

function casinoCardFace(card, small) {
  const box = document.createElement("div");
  const red = card.indexOf("♥") >= 0 || card.indexOf("♦") >= 0;
  box.className = "casino-card" + (small ? " small" : "") + (red ? " red" : "");
  box.textContent = card;
  return box;
}

function casinoCardBack(small) {
  const box = document.createElement("div");
  box.className = "casino-card back" + (small ? " small" : "");
  box.textContent = "•";
  return box;
}

// ---------- свой расчёт ----------

// Итог партии: ставка, начисление с возвратом ставки, чистое
// изменение — и разбор словами. Короткого «−20» мало: оно не
// объясняет проигрыша, а объяснение — единственное, что отличает игру
// от отъёма денег
function casinoMineLine(table) {
  const box = document.createElement("div");
  box.className = "casino-mine";
  const mine = (table.seats || []).find((one) => one.me);
  const last = table.last && table.last.seats
    ? Object.keys(table.last.seats)
        .map((key) => table.last.seats[key])
        .find((one) => mine && one.user === mine.user)
    : null;
  const done = mine && mine.said ? mine : (last || null);
  if (done && done.said) {
    const head = document.createElement("div");
    head.className = "casino-outcome";
    const net = done.paid - done.bet;
    head.textContent = done.said + " · " + (net >= 0 ? "+" : "") + net;
    head.classList.add(net > 0 ? "won" : (net < 0 ? "lost" : "even"));
    box.appendChild(head);

    const sums = document.createElement("div");
    sums.className = "casino-sums";
    sums.textContent = "Ставка " + done.bet + " · начислено " + done.paid;
    box.appendChild(sums);

    if (done.why) {
      const why = document.createElement("div");
      why.className = "casino-why";
      why.textContent = done.why;
      box.appendChild(why);
    }
    return box;
  }
  box.textContent = mine && mine.bet
    ? "Ваша ставка " + mine.bet
    : "Ставка не сделана";
  return box;
}

// ---------- кнопки ----------

function casinoControlsBox(data, table) {
  const box = document.createElement("div");
  if (!table.mine) {
    const note = document.createElement("p");
    note.className = "casino-phase";
    note.textContent = "Вы смотрите со стороны. Садитесь за свободное место.";
    box.appendChild(note);
    const away = document.createElement("div");
    away.className = "casino-actions";
    away.appendChild(button("К столам", {
      secondary: true,
      onClick: () => {
        casinoAt = 0;
        loadCasino();
      },
    }));
    box.appendChild(away);
    return box;
  }
  if (table.game === "dice") casinoDiceControls(box, table);
  else if (table.game === "roulette") casinoWheelControls(box, data, table);
  else if (table.game === "highcard") casinoPotControls(box, table);
  else casinoHandControls(box, table);
  return box;
}

// Подпись над рядом кнопок. Ряд из цифр сам по себе не говорит, что
// это: номинал фишки, номер места или сумма в кармане
function casinoHint(words) {
  const said = document.createElement("div");
  said.className = "casino-hint";
  said.textContent = words;
  return said;
}

// «Уйти» — выход из-за стола. Он же возвращает в лобби: за столом
// сидят, а не стоят рядом, и «встать» и «вернуться к столам» — это
// одно движение, а не два
function casinoLeaveButton() {
  return button("Уйти", {
    secondary: true,
    onClick: () => casinoAct({ action: "leave" }),
  });
}

// Что сейчас поставят: выбранное поле и номинал. Ничего не выбрано, а
// прошлая ставка была — кнопка предлагает её повторить, и сумма на
// ней видна. Само собой в казино не ставится ничего
function casinoPlaceButton(table) {
  const open = table.phase === "accept";
  const mine = (table.seats || []).find((one) => one.me) || {};
  if (table.game === "roulette" && casinoField) {
    return button("Сделать ставку", {
      disabled: !open,
      hint: "Приём ставок закрыт.",
      onClick: () => casinoAct({
        action: "bet", table: table.id, amount: casinoStake,
        spot: casinoField.spot, pick: casinoField.pick,
      }),
    });
  }
  if (table.game === "dice" && casinoPick) {
    return button("Сделать ставку", {
      disabled: !open,
      hint: "Приём ставок закрыт.",
      onClick: () => casinoAct({
        action: "bet", table: table.id, amount: casinoStake,
        pick: casinoPick,
      }),
    });
  }
  if (table.game === "blackjack") {
    return button("Сделать ставку", {
      disabled: !open,
      hint: "Приём ставок закрыт.",
      onClick: () => casinoAct({
        action: "bet", table: table.id, amount: casinoStake,
      }),
    });
  }
  if (table.again && !mine.bet) {
    return button("Повторить " + table.again, {
      disabled: !open,
      hint: "Приём ставок закрыт.",
      onClick: () => casinoAct({ action: "repeat", table: table.id }),
    });
  }
  return button("Сделать ставку", {
    disabled: true,
    hint: "Сначала выбери, на что ставишь.",
  });
}

// Что уйдёт по нажатию «Сделать ставку». Строкой над кнопками, а не
// на самой кнопке: «Сделать ставку · Красное 5» на телефоне ломается
// на три строки и читается хуже, чем два коротких предложения
function casinoChosenLine(table) {
  const said = document.createElement("div");
  said.className = "casino-chosen";
  const mine = (table.seats || []).find((one) => one.me) || {};
  if (table.game === "roulette" && casinoField) {
    said.textContent = "Ставка " + casinoStake + " на «"
      + casinoFieldTitle(casinoField) + "»";
  } else if (table.game === "dice" && casinoPick) {
    said.textContent = "Ставка " + casinoStake + " на «"
      + casinoPickTitle(casinoPick) + "»";
  } else if (table.game === "blackjack") {
    said.textContent = "Ставка " + casinoStake;
  } else if (table.again && !mine.bet) {
    said.textContent = "Повторить прошлую ставку: " + table.again;
  } else {
    said.textContent = "Выбери, на что ставишь";
  }
  return said;
}

function casinoDropButton(table) {
  const mine = (table.seats || []).find((one) => one.me) || {};
  return button("Отменить ставку", {
    secondary: true,
    disabled: table.phase !== "accept" || !mine.bet,
    hint: mine.bet ? "Приём ставок закрыт." : "Ставки нет.",
    onClick: () => casinoAct({ action: "clear", table: table.id }),
  });
}

/** Что не так со ставкой. Пусто — всё так.

    Те же три правила, что и у службы (`_check_stake`), и теми же
    словами: отказ, пришедший с сервера после нажатия, и отказ, видный
    до нажатия, должны читаться одинаково — иначе выходит, что правил
    два.  */
function casinoStakeOops(table, amount) {
  if (!amount || amount <= 0) return "Ставка должна быть больше нуля.";
  if (amount % table.step) return "Ставка должна быть кратна " + table.step + ".";
  if (amount < table.least) return "Наименьшая ставка — " + table.least + ".";
  if (amount > table.most) return "Наибольшая ставка — " + table.most + ".";
  return "";
}

/** Быстрые ставки и поле для своей.

    Лесенка — четыре привычные суммы, и верх у неё теперь сам потолок
    стола: прежде она шла «минимум ×1, ×2, ×5, ×10», и на столе с
    минимумом в двадцать выше двухсот было не подняться, хотя стол
    принимает тысячу. Поле рядом — для всего, что между ними. */
function casinoStakeRow(table, onPick) {
  const box = document.createElement("div");
  box.className = "casino-stake-box";

  const row = document.createElement("div");
  row.className = "casino-stakes";
  // Потолок стола — последняя ступень: до него должно хватать одного
  // нажатия, а не десяти прибавлений в поле
  const steps = [table.least, table.least * 2, table.least * 5, table.most];
  const seen = [];
  steps.forEach((one) => {
    if (one <= table.most && one >= table.least && !seen.includes(one)) {
      seen.push(one);
    }
  });
  if (!casinoStake || casinoStakeOops(table, casinoStake)) {
    casinoStake = table.least;
  }
  seen.forEach((one) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = casinoStake === one ? "on" : "";
    btn.textContent = num(one);
    btn.addEventListener("click", () => {
      casinoStake = one;
      if (onPick) onPick(one);
      renderCasino(casinoData, true);
    });
    row.appendChild(btn);
  });
  box.appendChild(row);

  // Стол, у которого ставка одна на всех, своей не знает: там не
  // ставка, а взнос, и менять его нельзя
  if (table.least >= table.most) return box;

  const own = document.createElement("div");
  own.className = "casino-own";
  const field = document.createElement("input");
  field.type = "number";
  field.className = "field-input";
  field.min = String(table.least);
  field.max = String(table.most);
  field.step = String(table.step);
  field.inputMode = "numeric";
  field.placeholder = "Своя: " + table.least + "–" + num(table.most);
  // Своя ставка живёт между перерисовками: экран казино перерисовывает
  // себя каждые полсекунды, и набранное иначе стиралось бы на полуслове
  field.value = casinoOwnTyped;
  field.addEventListener("input", (event) => {
    casinoOwnTyped = event.target.value;
    said.textContent = "";
  });

  const go = document.createElement("button");
  go.type = "button";
  go.className = "casino-own-go";
  go.textContent = "Поставить";

  const said = document.createElement("p");
  said.className = "casino-own-oops";

  function take() {
    const amount = Math.trunc(Number(casinoOwnTyped));
    const oops = casinoStakeOops(table, amount);
    if (oops) {
      said.textContent = oops;
      return;
    }
    casinoStake = amount;
    casinoOwnTyped = "";
    if (onPick) onPick(amount);
    renderCasino(casinoData, true);
  }

  go.addEventListener("click", take);
  field.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      take();
    }
  });

  own.append(field, go);
  box.append(own, said);
  return box;
}

function casinoDiceControls(box, table) {
  const open = table.phase === "accept";
  box.appendChild(casinoHint("Выбирай размер ставки"));
  box.appendChild(casinoStakeRow(table));
  box.appendChild(casinoHint("Выбирай, на что ставишь"));

  const picks = document.createElement("div");
  picks.className = "casino-picks";
  [["under", "Меньше 7", "×2,3"], ["seven", "Ровно 7", "×5,75"],
   ["over", "Больше 7", "×2,3"]].forEach(([code, title, odds]) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "casino-pick" + (casinoPick === code ? " on" : "");
    btn.disabled = !open;
    const name = document.createElement("span");
    name.textContent = title;
    const pays = document.createElement("span");
    pays.className = "odds";
    pays.textContent = odds;
    btn.append(name, pays);
    // Нажатие выбирает исход, а не ставит: ставит «Сделать ставку».
    // Деньги не должны уходить от касания поля
    btn.addEventListener("click", () => {
      casinoPick = code;
      renderCasino(casinoData, true);
    });
    picks.appendChild(btn);
  });
  box.appendChild(picks);
  box.appendChild(casinoChosenLine(table));

  const actions = document.createElement("div");
  actions.className = "casino-actions";
  actions.appendChild(casinoPlaceButton(table));
  actions.appendChild(casinoDropButton(table));
  actions.appendChild(casinoLeaveButton());
  box.appendChild(actions);
}

function casinoWheelControls(box, data, table) {
  const open = table.phase === "accept";
  box.appendChild(casinoHint("Выбирай размер ставки"));
  box.appendChild(casinoStakeRow(table));
  box.appendChild(casinoHint("Выбирай, на что ставишь"));

  const fields = document.createElement("div");
  fields.className = "casino-fields";
  (data.fields || []).forEach((one) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "casino-field"
      + (one.pick === "red" ? " red" : "")
      + (one.pick === "black" ? " black" : "")
      + (casinoSameField(one) ? " on" : "");
    btn.disabled = !open;
    btn.textContent = casinoFieldTitle(one);
    const put = casinoOnSpot(table, one.spot, one.pick);
    if (put) {
      const mark = document.createElement("span");
      mark.className = "chip-count";
      mark.textContent = put + " ×" + one.odds;
      btn.appendChild(mark);
    }
    // Нажатие выбирает поле, а не кладёт фишку: кладёт её «Сделать
    // ставку». Деньги не должны уходить от касания стола
    btn.addEventListener("click", () => {
      casinoField = { spot: one.spot, pick: one.pick };
      renderCasino(casinoData, true);
    });
    fields.appendChild(btn);
  });
  box.appendChild(fields);

  if (casinoGrid) {
    const grid = document.createElement("div");
    grid.className = "casino-numbers";
    const pickNumber = (number) => {
      casinoField = { spot: "number", pick: String(number) };
      casinoGrid = false;
      renderCasino(casinoData, true);
    };
    const zero = document.createElement("button");
    zero.type = "button";
    zero.className = "zero"
      + (casinoSameField({ spot: "number", pick: "0" }) ? " on" : "");
    zero.textContent = "0";
    zero.disabled = !open;
    zero.addEventListener("click", () => pickNumber(0));
    grid.appendChild(zero);
    for (let number = 1; number <= 36; number += 1) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = ((data.reds || []).indexOf(number) >= 0 ? "red" : "")
        + (casinoSameField({ spot: "number", pick: String(number) })
          ? " on" : "");
      btn.textContent = String(number);
      btn.disabled = !open;
      const put = casinoOnSpot(table, "number", String(number));
      if (put) btn.textContent = number + " · " + put;
      btn.addEventListener("click", () => pickNumber(number));
      grid.appendChild(btn);
    }
    box.appendChild(grid);
  }

  box.appendChild(casinoChosenLine(table));
  const actions = document.createElement("div");
  actions.className = "casino-actions";
  actions.appendChild(casinoPlaceButton(table));
  actions.appendChild(casinoDropButton(table));
  actions.appendChild(button(casinoGrid ? "Скрыть числа" : "На число", {
    secondary: true,
    onClick: () => {
      casinoGrid = !casinoGrid;
      renderCasino(casinoData, true);
    },
  }));
  actions.appendChild(casinoLeaveButton());
  box.appendChild(actions);
}

function casinoSameField(one) {
  return !!casinoField && casinoField.spot === one.spot
    && String(casinoField.pick) === String(one.pick);
}

function casinoFieldTitle(one) {
  const titles = {
    red: "Красное", black: "Чёрное", even: "Чёт", odd: "Нечет",
    low: "1–18", high: "19–36", 1: "1–12", 2: "13–24", 3: "25–36",
  };
  if (one.spot === "number") return "Число " + one.pick;
  return titles[one.pick] || one.pick;
}

function casinoOnSpot(table, spot, pick) {
  const mine = (table.seats || []).find((one) => one.me);
  if (!mine || !mine.bets) return 0;
  return mine.bets
    .filter((one) => one.spot === spot && String(one.pick) === String(pick))
    .reduce((sum, one) => sum + one.amount, 0);
}

function casinoPotControls(box, table) {
  const mine = (table.seats || []).find((one) => one.me) || {};
  const actions = document.createElement("div");
  actions.className = "casino-actions";
  if (table.phase === "accept") {
    actions.appendChild(button(
      mine.ready ? "Взнос принят" : "Участвовать за " + table.least,
      {
        disabled: !!mine.ready,
        onClick: () => casinoAct({ action: "join", table: table.id }),
      }
    ));
  } else if (table.phase === "play") {
    actions.appendChild(button("Открыть карту", {
      disabled: !!mine.open || !(mine.cards && mine.cards.length),
      onClick: () => casinoAct({ action: "open", table: table.id }),
    }));
  } else {
    const note = document.createElement("p");
    note.className = "casino-phase";
    note.textContent = "Партия идёт. Следующая начнётся сама.";
    box.appendChild(note);
  }
  actions.appendChild(casinoLeaveButton());
  box.appendChild(actions);
}

function casinoHandControls(box, table) {
  const mine = (table.seats || []).find((one) => one.me) || {};
  const actions = document.createElement("div");
  actions.className = "casino-actions";
  if (table.phase === "accept") {
    box.appendChild(casinoHint("Выбирай размер ставки"));
    box.appendChild(casinoStakeRow(table));
    box.appendChild(casinoChosenLine(table));
    actions.appendChild(casinoPlaceButton(table));
    actions.appendChild(casinoDropButton(table));
    actions.appendChild(casinoLeaveButton());
    box.appendChild(actions);
    return;
  }
  const myTurn = table.phase === "turns" && mine.turn;
  actions.appendChild(button("Ещё карту", {
    disabled: !myTurn,
    hint: "Сейчас не твой ход.",
    onClick: () => casinoAct({ action: "move", move: "hit", table: table.id }),
  }));
  actions.appendChild(button("Хватит", {
    secondary: true,
    disabled: !myTurn,
    hint: "Сейчас не твой ход.",
    onClick: () => casinoAct({
      action: "move", move: "stand", table: table.id,
    }),
  }));
  actions.appendChild(casinoLeaveButton());
  box.appendChild(actions);
}

// ---------- «Карусель удачи» ----------
//
// Игра без стола: мест нет, крутить её могут сколько угодно человек
// разом. Лента при этом общая — её считает сервер от времени, и двое
// у барабана видят одно и то же.
//
// Как и за столами, экран ничего не решает: приз выбран в момент
// нажатия, до первого кадра. Пять секунд вращения только показывают
// уже решённое, и вернувшийся из фона видит не начало, а итог.

let casinoDrawOpen = false; // открыта ли карусель
let casinoSpunAt = 0; // какое вращение уже отыграно

function openCasinoDraw() {
  casinoDrawOpen = true;
  casinoAt = 0;
  renderCasino(casinoData, true);
}

// Плашка карусели в лобби: своим цветом и поверх столов
function casinoDrawCard(draw) {
  const box = document.createElement("section");
  box.className = "casino-draw-card";

  if (draw.cover) {
    const pic = casinoPic(draw.cover, "casino-cover");
    if (pic) box.appendChild(pic);
  }
  const words = document.createElement("div");
  words.className = "casino-draw-words";
  const head = document.createElement("h3");
  head.textContent = "🎡 " + draw.title;
  const about = document.createElement("p");
  about.className = "casino-about";
  about.textContent = draw.about + " Ролл — " + draw.price + " жетонов.";
  words.append(head, about);
  words.appendChild(button("Играть", { onClick: openCasinoDraw }));
  box.appendChild(words);
  return box;
}

// ---------- сам барабан ----------

function casinoDrawBox(data) {
  const draw = data.draw || {};
  const box = document.createElement("section");
  box.className = "casino carousel";

  // В рамке только лента, и рамка по ней и скроена. Прежде под лентой
  // стояла подпись про цену ролла — цена названа на кнопке, и дважды
  // её говорить незачем, — а под подписью пустовала половина экрана
  const felt = document.createElement("div");
  felt.className = "casino-felt";
  felt.appendChild(casinoBeltBox(draw));
  box.appendChild(felt);

  const said = casinoPrizeBox(draw);
  if (said) box.appendChild(said);

  if (draw.open === false) {
    const shut = document.createElement("p");
    shut.className = "casino-shut";
    shut.textContent = draw.shut || "Казино закрыто.";
    box.appendChild(shut);
  }
  box.appendChild(casinoDrawActions(draw));
  return box;
}

// ---------- ход ленты ----------
//
// Лента едет кадрами, а не разметкой. Разметкой — это CSS-анимация по
// кругу: ровно, дёшево и само собой. Но остановить её на нужном
// предмете нельзя, а в карусели вся соль в остановке.
//
// Поэтому смещение считается тут. Вхолостую лента ползёт с постоянной
// скоростью и заворачивается ровно на длину одной копии товара: за
// краем лежит то же самое, шва не видно и прыжка нет. Бесконечная она
// по этой причине, а не потому, что товара много.
//
// На ролле лента уходит с места рывком и тормозит до полной остановки
// под меткой — и дальше стоит, пока приз не разберут. Приз назван
// сервером ещё до первого кадра, и всё вращение считается от него
// назад: где встать, сколько проехать и за сколько.

const CASINO_BELT_SPEED = 75;   // точек в секунду вхолостую
// Сколько предметов проматывает рывок. Счёт в предметах, а не в копиях
// товара, — нарочно: копия тем короче, чем меньше призов в барабане, и
// когда владелец переложил лестницу уровней, призов стало девятнадцать
// вместо тридцати трёх. Путь «пять копий» укоротился вместе с ними на
// треть, а с ним и хвост, по которому лента подползает к метке: вместо
// полудюжины предметов за последние секунды оставалось три. В
// предметах путь от длины копии не зависит, и лента едет одинаково при
// любом барабане
const CASINO_BELT_PATH = 165;
const CASINO_BELT_EDGE = 12;    // ближе этого к краю карточки не встаём

let casinoBeltRun = null;   // узел ленты
let casinoBeltCodes = [];   // что на ней лежит, по порядку
let casinoBeltX = 0;        // смещение, точек (вперёд по ленте — минус)
let casinoBeltWide = 0;     // длина одной копии товара
let casinoBeltSpin = null;  // {from, to, start, ms} — пока крутится
let casinoBeltHold = false; // стоит на призе и больше не едет
let casinoBeltWas = 0;      // время прошлого кадра
let casinoBeltSpun = "";    // какое вращение уже посчитано
let casinoBeltRest = null;  // на чём стоим: {code, slip}
let casinoBeltAsk = 0;      // заказанный кадр, 0 — ни одного
let casinoBeltShow = false; // показать приз, как только лента встанет

function casinoBeltBox(draw) {
  const road = document.createElement("div");
  road.className = "casino-belt";
  const goods = draw.belt || [];
  const belt = document.createElement("div");
  belt.className = "casino-belt-run";
  // Лента едет по кругу: товар кладём дважды, и шов не виден
  goods.concat(goods).forEach(
    (one) => belt.appendChild(casinoPrizeCard(one))
  );
  road.appendChild(belt);

  const mark = document.createElement("div");
  mark.className = "casino-belt-mark";
  road.appendChild(mark);

  casinoBeltRun = belt;
  casinoBeltCodes = goods.map((one) => one.code);
  casinoBeltWide = 0; // померяем, когда лента ляжет
  casinoBeltRide(draw);
  // Смещение переживает перерисовку: узел новый, а лента та же, и
  // начинать её с нуля значило бы дёрнуть на ровном месте. Доводить
  // её до места тут нечем — узел ещё не в документе, мерить нечего;
  // этим займётся `casinoBeltPaint` сразу после вставки
  belt.style.transform = "translateX(" + casinoBeltX + "px)";
  return road;
}

// Что лента делает дальше: едет вхолостую, крутится или стоит на призе
function casinoBeltRide(draw) {
  const prize = draw.prize;
  if (!prize) {
    casinoBeltSpin = null;
    casinoBeltHold = false;
    casinoBeltSpun = "";
    casinoBeltRest = null;
  }
  casinoBeltAwait();
}

function casinoBeltAwait() {
  if (!casinoBeltAsk) {
    casinoBeltAsk = requestAnimationFrame(casinoBeltStep);
  }
}

// Длина одной копии товара — по тому, на сколько вторая копия
// отстоит от первой. Мерить можно только лёгшую ленту, поэтому мерим
// в первом же кадре, а не при сборке
function casinoBeltMeasure(belt) {
  if (casinoBeltWide) return;
  const half = belt.children.length / 2;
  if (!half) return;
  casinoBeltWide =
    belt.children[half].offsetLeft - belt.children[0].offsetLeft;
}

function casinoBeltStep(ts) {
  casinoBeltAsk = 0;
  if (!casinoBeltPaint(ts, true)) return;
  casinoBeltAwait();
}

// Поставить ленту туда, где она должна быть в этот миг. Зовётся и
// кадром, и перерисовкой: узел рождается новым, а лента та же, и
// ждать кадра, чтобы довести её до места, нельзя — под нагрузкой
// кадр может и не прийти, а приз на экране уже назван
function casinoBeltPaint(ts, moving) {
  const belt = casinoBeltRun;
  if (!belt || !belt.isConnected) {
    casinoBeltWas = 0;
    return false;
  }
  // Первый кадр и возвращение из фона: шага не было, и ленту за это
  // время никуда не двигаем — иначе она прыгнула бы на всю отлучку
  const span = casinoBeltWas && moving ? Math.min(100, ts - casinoBeltWas) : 0;
  if (moving) casinoBeltWas = ts;
  casinoBeltMeasure(belt);

  const prize = casinoData && casinoData.draw && casinoData.draw.prize;
  const mine = prize ? prize.code + ":" + prize.at : "";
  if (prize && mine !== casinoBeltSpun && casinoBeltWide) {
    casinoBeltSpun = mine;
    casinoBeltAim(prize, ts);
  }

  const landed = casinoBeltSettle(ts);
  if (!casinoBeltSpin && !casinoBeltHold) {
    casinoBeltX -= CASINO_BELT_SPEED * span / 1000;
  }
  // Пока стоим — место пересчитываем от живой ленты, а не помним с
  // мига прицеливания. Между прицелом и остановкой проходит семь
  // секунд, и за них ленту успевают пересобрать: узел становится
  // новым, а мерка — старой. Пересчёт стоит дёшево (лента не едет) и
  // снимает целый разряд промахов мимо приза
  if (casinoBeltHold && casinoBeltRest) {
    const where = casinoBeltWant(
      casinoBeltRest.code, casinoBeltRest.slip
    );
    if (where !== null) casinoBeltX = where;
  }
  if (casinoBeltWide) {
    while (casinoBeltX <= -casinoBeltWide) casinoBeltX += casinoBeltWide;
    while (casinoBeltX > 0) casinoBeltX -= casinoBeltWide;
  }
  belt.style.transform = "translateX(" + casinoBeltX + "px)";

  // Лента встала — приз показываем сразу, а не на следующем опросе:
  // ждать секунду с остановившимся барабаном некуда. Но только из
  // кадра: звать перерисовку из самой перерисовки значит входить в
  // неё второй раз, пока первая не достроила экран
  if (landed && moving && casinoBeltShow && casinoData) {
    casinoBeltShow = false;
    renderCasino(casinoData, true);
  }
  return true;
}

// Как лента тормозит. Одной степенью такого не выразить: нужен и
// рывок, в который лента сливается в полосу, и долгий выкат шагом.
//
// Поэтому степеней две. Пятая даёт рывок: она тает почти сразу, и за
// первую секунду лента успевает смотать две с половиной копии товара.
// Полуторная тает медленно и держит хвост: последние две с половиной
// секунды мимо метки идёт полдюжины предметов, и их успеваешь
// прочитать — ради этого всё и затевалось. Доля между ними подобрана
// по числу предметов в хвосте, а не на глаз.
const CASINO_EASE_RUSH = 0.85; // доля рывка
const CASINO_EASE_HARD = 5;    // степень рывка
const CASINO_EASE_SOFT = 1.7;  // степень выката

function casinoBeltEase(part) {
  const left = 1 - part;
  return 1 - (
    CASINO_EASE_RUSH * Math.pow(left, CASINO_EASE_HARD)
    + (1 - CASINO_EASE_RUSH) * Math.pow(left, CASINO_EASE_SOFT)
  );
}

// Где лента должна быть в этот миг, если идёт вращение. Отвечает,
// встала ли она только что.
//
// Считается от времени, а не от числа кадров: кадр может и не успеть —
// под нагрузкой их выдают как придётся, — а приз от этого уехать не
// должен
function casinoBeltSettle(ts) {
  if (!casinoBeltSpin) return false;
  const run = casinoBeltSpin;
  const part = run.ms > 0 ? Math.min(1, (ts - run.start) / run.ms) : 1;
  casinoBeltX = run.from + (run.to - run.from) * casinoBeltEase(part);
  if (part < 1) return false;
  casinoBeltSpin = null;
  casinoBeltHold = true;
  casinoBeltRest = { code: run.code, slip: run.slip };
  return true;
}

// Где должна стоять лента, чтобы под меткой был этот приз. Считается
// от живой ленты: все три числа — мерки узлов, которые сейчас на
// экране. `slip` сдвигает остановку с середины карточки к краю
function casinoBeltWant(code, slip) {
  const belt = casinoBeltRun;
  const seat = casinoBeltCodes.indexOf(code);
  if (!belt || !belt.isConnected || seat < 0) return null;
  const card = belt.children[seat];
  if (!card || !card.offsetWidth) return null;
  const mark = belt.parentElement.clientWidth / 2;
  return mark - (card.offsetLeft + card.offsetWidth / 2) + slip;
}

// Куда и как долго ехать. Считается от приза: он известен до первого
// кадра, и лента не выбирает — она доезжает до названного
function casinoBeltAim(prize, ts) {
  const belt = casinoBeltRun;
  const seat = casinoBeltCodes.indexOf(prize.code);
  const card = seat >= 0 ? belt.children[seat] : null;
  if (!card) { // приза нет на ленте — вставать некуда
    casinoBeltHold = true;
    return;
  }
  // Встать можно и краешком под метку, а не серединой: так остаётся
  // интрига до последнего, и видно, что лежало рядом
  const slip = (Math.random() - 0.5)
    * Math.max(0, card.offsetWidth - CASINO_BELT_EDGE * 2);
  const want = casinoBeltWant(prize.code, slip);
  if (want === null) { // pragma: лента исчезла между кадрами
    casinoBeltHold = true;
    return;
  }

  const now = (Date.now() + casinoDrift) / 1000;
  const left = Math.max(0, prize.ready - now);
  const slow = window.matchMedia
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (left < 0.4 || slow) {
    // Вращение уже кончилось — или человек просил поменьше движения
    casinoBeltX = want;
    casinoBeltSpin = null;
    casinoBeltHold = true;
    casinoBeltRest = { code: prize.code, slip };
    return;
  }
  const ms = left * 1000;
  // Путь задан предметами, а ехать лента умеет копиями: переводим одно
  // в другое по тому, сколько призов лежит в копии
  const far = casinoBeltWide
    * (CASINO_BELT_PATH / Math.max(1, casinoBeltCodes.length))
    * Math.min(1, ms / 5000);
  const from = casinoBeltX;
  const rounds = Math.ceil((want - from + far) / casinoBeltWide);
  casinoBeltSpin = {
    from, to: want - rounds * casinoBeltWide, start: ts, ms,
    code: prize.code, slip,
  };
  casinoBeltHold = false;
  casinoBeltShow = true;
}

function casinoPrizeCard(one) {
  const card = document.createElement("div");
  card.className = "casino-prize kind-" + one.kind;
  card.dataset.code = one.code;
  if (one.image) {
    const pic = casinoPic(one.image, "");
    if (pic) card.appendChild(pic);
  }
  const name = document.createElement("div");
  name.className = "casino-prize-name";
  name.textContent = one.title;
  const price = document.createElement("div");
  price.className = "casino-prize-price";
  if (one.kind === "chips") {
    const coin = casinoChipIcon();
    if (coin) price.appendChild(coin);
    price.appendChild(document.createTextNode(
      (coin ? " " : "🎟 ") + one.price
    ));
  } else {
    price.textContent = one.price + " 💰";
  }
  card.append(name, price);
  return card;
}

// Крутится ли барабан прямо сейчас: приз уже выбран, но пять секунд
// ещё не вышли
function casinoDrawSpinning(draw) {
  const prize = draw.prize;
  if (!prize) return false;
  const now = (Date.now() + casinoDrift) / 1000;
  return now < prize.ready;
}

// Что сказать про приз. Сказать нечего — и места под это не занимаем:
// пока барабан не крутили, под лентой нет ничего
function casinoPrizeBox(draw) {
  const prize = draw.prize;
  if (!prize) return null;
  const box = document.createElement("div");
  box.className = "casino-middle";
  if (casinoDrawSpinning(draw)) {
    const said = document.createElement("div");
    said.className = "casino-shout";
    said.textContent = "…";
    box.appendChild(said);
    return box;
  }
  const shout = document.createElement("div");
  shout.className = "casino-shout";
  shout.textContent = prize.title;
  box.appendChild(shout);

  const sums = document.createElement("div");
  sums.className = "casino-sums";
  sums.textContent = prize.kind === "chips"
    ? "Прямо на счёт, сдавать нечего"
    : "Цена в лавке " + prize.price
      + " 💰 · сдача " + prize.sells_for + " жетонов";
  box.appendChild(sums);
  return box;
}

function casinoDrawActions(draw) {
  const row = document.createElement("div");
  row.className = "casino-actions";
  const prize = draw.prize;
  const spinning = casinoDrawSpinning(draw);

  if (prize && !spinning) {
    const chips = prize.kind === "chips";
    row.appendChild(button(chips ? "Забрать жетоны" : "Забрать себе", {
      onClick: () => casinoAct({ action: "take" }),
    }));
    // Жетоны не сдают: они и так жетоны
    if (!chips) {
      row.appendChild(button("Сдать за " + prize.sells_for, {
        secondary: true,
        onClick: () => casinoAct({ action: "sell" }),
      }));
    }
  } else {
    row.appendChild(button("Ролл за " + (draw.price || 250), {
      disabled: spinning || draw.open === false,
      hint: spinning ? "Барабан ещё крутится." : (draw.shut || "Закрыто."),
      onClick: () => casinoAct({ action: "roll" }),
    }));
  }
  row.appendChild(button("К столам", {
    secondary: true,
    onClick: () => {
      casinoDrawOpen = false;
      renderCasino(casinoData, true);
    },
  }));
  return row;
}
