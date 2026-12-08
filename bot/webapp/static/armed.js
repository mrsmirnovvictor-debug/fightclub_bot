// Макет вооружённой дуэли: два бойца, ручные события, покадровый показ.
//
// Что здесь делается и чего не делается. Сцена **показывает**: берёт
// полосу, вырезает кадр и ставит фигуру на пол. Она не считает бой,
// не решает исход и не знает правил — события задаёт человек кнопками.
// Подключат к игре — исход будет приходить с сервера, а эта машинка
// останется той же.
//
// **Кадры режутся по тому, что прислал сервер.** Пока точной разметки
// нет, он присылает ровную сетку 362 точки, и страница пишет об этом
// прямо: равная нарезка режет оружие на широких замахах и на падении.
// Появится манифест рядом с полосами — те же поля придут из него, и
// менять здесь будет нечего.
//
// **Бойца разворачиваем к сопернику целиком.** Зеркалим холст вместе с
// опорой, а не картинку отдельно: иначе фигура уезжает от своей точки
// на полу. Куда смотрит фигура на самой полосе, знает сервер
// (`facing`), а кнопка «⇄» рядом с выбором снаряжения позволяет
// проверить это глазами, не правя код.
//
// **И бойцы сходятся.** Замах и шаг подают фигуру к сопернику: без
// этого удар выглядит ударом по воздуху — оба стоят на своих местах и
// машут.

var ARMED = null;
var scene = {
  left: null,
  right: null,
  // Что показываем: сторона, набор, ряд
  who: "left",
  set: "move",
  row: "idle",
  // Где в раскадровке стоим
  step: 0,
  at: 0,
  playing: true,
  speed: 1,
  // Назад или вперёд идёт качание «туда-обратно»
  ahead: true,
  frame: null,
  was: 0,
};

// Пол сцены и рост фигуры в логических единицах. Те же числа, что у
// кулачной сцены: боец с топором обязан стоять на том же полу и быть
// того же роста, иначе две сцены нельзя поставить рядом
var SCENE = { width: 740, height: 370, floor: 332 };

// Куда смотрит фигура на полосе: сервер говорит один раз на всю
// графику, кнопка «⇄» правит это на месте, когда полосы перерисуют
var mirrored = { left: false, right: false };

/** Насколько боец подан к сопернику на этом кадре: от нуля до единицы.
 *
 * Замах: первые кадры — сближение, середина — на дистанции удара,
 * последний — отход. Шаг идёт ровно от кадра к кадру: он и есть
 * сближение. Остальное на месте: реакция и уклонение — это ответ на
 * чужой удар, и уходить на них вперёд незачем.
 */
function lean(set, row, step, frames) {
  var last = Math.max(1, frames - 1);
  if (set === "move" && row === "step") return step / last;
  if (set !== "attack") return 0;
  if (step <= 1) return step / 2;
  if (step >= last) return 0.55;
  return 1;
}

function el(id) {
  return document.getElementById(id);
}

function option(value, title) {
  var one = document.createElement("option");
  one.value = value;
  one.textContent = title;
  return one;
}

/** Все линии стенда: снаряжения игрока и рейдовые противники.
 *
 * Полосы у них одни и те же — шесть поз в картинке 2172×724, — и
 * смотреть их надо тем же глазом. Разводит их только список выбора:
 * бита танка и босс казино стоят в разных группах, потому что одно
 * надевает игрок, а второе выходит против него.
 */
function allLines() {
  return (ARMED.kits || []).concat(ARMED.raids || []);
}

function kitOf(code) {
  var all = allLines();
  for (var i = 0; i < all.length; i += 1) {
    if (all[i].code === code) return all[i];
  }
  return all[0];
}

/** Ряд, который сейчас показывают, со всеми его кадрами. */
function rowNow() {
  var kit = scene[scene.who];
  if (!kit) return null;
  var set = kit.sets[scene.set];
  if (!set) return null;
  return set.rows[scene.row] || null;
}

// ---------- картинки ----------
//
// Полосы лежат в бакете, и читать их пиксели страница не умеет и не
// должна: `drawImage` чужой origin рисует и без CORS. Поэтому кадр
// вырезается прямоугольником из картинки, а не разбором пикселей

var pictures = {};

function picture(url) {
  if (!url) return null;
  var known = pictures[url];
  if (known) return known;
  var image = new Image();
  image.src = url;
  pictures[url] = image;
  return image;
}

/** Загрузить все полосы снаряжения разом: в макете их полтора десятка. */
function warm(kit) {
  Object.keys(kit.sets).forEach(function (name) {
    var rows = kit.sets[name].rows;
    Object.keys(rows).forEach(function (row) {
      picture(rows[row].url);
    });
  });
}

// ---------- показ ----------

function drawFighter(ctx, kit, side, set, row, step) {
  if (!kit || !row || !row.frames.length) return;
  var image = picture(row.url);
  if (!image || !image.complete || !image.naturalWidth) return;
  var frame = row.frames[Math.min(step, row.frames.length - 1)];
  var rect = frame.rect;
  // Фигура ростом с полосу: ставим её так, чтобы низ кадра лёг на пол
  var scale = (SCENE.floor - 20) / ARMED.strip.height;
  var width = rect.w * scale;
  var height = rect.h * scale;
  // Куда ему идти: левый сходится вправо, правый влево
  var toward = side === "left" ? 1 : -1;
  var close = lean(set, row.name, step, row.frames.length) * ARMED.approach;
  var anchor = (side === "left" ? SCENE.width * 0.33 : SCENE.width * 0.67)
    + toward * close;

  ctx.save();
  ctx.translate(anchor, SCENE.floor);
  // Боец смотрит на соперника: отражаем того, кто на полосе отвёрнут
  ctx.scale(mirrored[side] ? -1 : 1, 1);
  // Низ полосы — не пол: под подошвами у художника остаётся пустой
  // запас, и на него кадр опускают. Иначе боец висит в воздухе, и
  // рядом с безоружным соперником это видно сразу
  var below = (ARMED.strip.foot || 0) * scale;
  ctx.drawImage(
    image, rect.x, rect.y, rect.w, rect.h,
    -width / 2, -height + below, width, height
  );
  ctx.restore();
}

function drawScene() {
  var canvas = el("armed-canvas");
  var ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, SCENE.width, SCENE.height);

  // Пол: без линии не видно, стоят бойцы на земле или висят
  ctx.fillStyle = "#15181d";
  ctx.fillRect(0, 0, SCENE.width, SCENE.height);
  ctx.strokeStyle = "#2b313a";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(0, SCENE.floor);
  ctx.lineTo(SCENE.width, SCENE.floor);
  ctx.stroke();

  ["left", "right"].forEach(function (side) {
    var kit = scene[side];
    if (!kit) return;
    // Тот, кого показывают, играет выбранный ряд; второй стоит в стойке
    var mine = side === scene.who;
    var row = mine ? rowNow() : kit.sets.move.rows.idle;
    var set = mine ? scene.set : "move";
    drawFighter(ctx, kit, side, set, row, mine ? scene.step : 0);
  });
}

/** Следующий кадр ряда по его правилу повтора. */
function advance() {
  var row = rowNow();
  if (!row) return;
  var last = row.frames.length - 1;
  var loop = ARMED.loops[scene.row] || "once";
  if (loop === "hold" && scene.step >= last) return;
  if (loop === "pingpong") {
    if (scene.ahead && scene.step >= last) scene.ahead = false;
    else if (!scene.ahead && scene.step <= 0) scene.ahead = true;
    scene.step += scene.ahead ? 1 : -1;
    return;
  }
  scene.step = scene.step >= last ? 0 : scene.step + 1;
}

function tick(now) {
  scene.frame = requestAnimationFrame(tick);
  if (!scene.was) scene.was = now;
  var gone = now - scene.was;
  scene.was = now;
  if (scene.playing) {
    var row = rowNow();
    var hold = row && row.frames.length
      ? row.frames[Math.min(scene.step, row.frames.length - 1)].ms
      : 100;
    scene.at += gone * scene.speed;
    while (scene.at >= hold) {
      scene.at -= hold;
      advance();
    }
  }
  drawScene();
  sayState();
}

function sayState() {
  var row = rowNow();
  var kit = scene[scene.who];
  if (!row || !kit) return;
  var where = scene.set + " · " + scene.row;
  el("armed-state").textContent =
    where + " · кадр " + (scene.step + 1) + " из " + row.frames.length
    + (kit.exact ? " · разметка по силуэтам" : " · разметка ровной сеткой")
    + " · " + (row.file || "полосы нет");
}

// ---------- кнопки ----------

function pickRows() {
  var kit = scene[scene.who];
  var what = el("what");
  what.textContent = "";
  // Ряды движения спрашиваем у самой линии: у охраны базы шага нет
  // вовсе — она стреляет с места, — и кнопка «Шаг» показывала бы ей
  // пустую клетку
  (kit.moves || ARMED.move_rows).forEach(function (row) {
    what.appendChild(option("move:" + row, {
      idle: "Стойка", step: "Шаг", ko: "Нокаут",
    }[row] || row));
  });
  [["attack", "Удар"], ["block", "Блок"], ["hit", "Реакция"],
   ["dodge", "Уклонение"]].forEach(function (pair) {
    what.appendChild(option(pair[0], pair[1]));
  });
  what.value = scene.set === "move" ? "move:" + scene.row : scene.set;

  // Ряды замаха — тоже у линии: боссу казино кувалду нарисовали по
  // всем пяти зонам порознь, а игроку и охране — тремя группами
  var zone = el("zone");
  zone.textContent = "";
  (kit.rows || ARMED.groups).forEach(function (group) {
    zone.appendChild(option(group, {
      "head-chest": "Голова и корпус",
      "belly-belt": "Живот и пояс",
      legs: "Ноги",
      head: "Голова",
      chest: "Корпус",
      belly: "Живот",
      belt: "Пояс",
    }[group] || group));
  });

  var hand = el("hand");
  hand.textContent = "";
  kit.hands.forEach(function (one) {
    hand.appendChild(option(one, one === "right" ? "Правая" : "Левая"));
  });
  // Рука есть только у парного хвата: одной рукой выбирать нечего
  el("hand-field").classList.toggle("off", kit.hands.length < 2);
}

function aimRow() {
  var kit = scene[scene.who];
  var what = el("what").value;
  if (what.indexOf("move:") === 0) {
    scene.set = "move";
    scene.row = what.slice(5);
  } else {
    scene.set = what;
    var group = el("zone").value;
    scene.row = what === "attack" && kit.hands.length
      ? el("hand").value + "." + group
      : group;
  }
  scene.step = 0;
  scene.at = 0;
  scene.ahead = true;
  var zoneless = scene.set === "move";
  el("zone").disabled = zoneless;
  el("zone").classList.toggle("off", zoneless);
  el("hand-field").classList.toggle(
    "off", zoneless || scene.set !== "attack" || kit.hands.length < 2
  );
  sayState();
}

function listStrips() {
  var kit = scene[scene.who];
  var box = el("armed-strips");
  box.textContent = "";
  if (kit.missing.length) {
    var gap = document.createElement("p");
    gap.className = "bench-line";
    gap.textContent = "Не прислано: " + kit.missing.join(", ");
    box.appendChild(gap);
  }
  Object.keys(kit.sets).forEach(function (name) {
    var rows = kit.sets[name].rows;
    Object.keys(rows).forEach(function (row) {
      var line = document.createElement("a");
      line.className = "bench-strip";
      line.href = rows[row].url;
      line.target = "_blank";
      line.rel = "noreferrer";
      line.textContent = name + " · " + row + " — " + (rows[row].file || "нет");
      box.appendChild(line);
    });
  });
}

function pickKit(side) {
  var code = el(side + "-kit").value;
  scene[side] = kitOf(code);
  warm(scene[side]);
  // Сторона своя у каждой линии: сменили линию — пересчитали разворот,
  // иначе босс, нарисованный влево, встал бы спиной к сопернику
  faceEachOther();
  if (side === scene.who) {
    pickRows();
    aimRow();
    listStrips();
  }
}

/** Куда смотрит фигура этой линии на своей полосе.
 *
 * Сторона у каждой линии своя: босса казино нарисовали смотрящим
 * влево, сразу под его место справа, а снаряжения игрока и охрану
 * базы — вправо. Общее поле выдачи остаётся запасным ответом: оно
 * верно для всей графики игрока.
 */
function facingOf(kit) {
  return (kit && kit.facing) || ARMED.facing;
}

/** Кого разворачивать, чтобы оба смотрели друг на друга.
 *
 * Фигура на полосе смотрит в одну сторону, и к сопернику её
 * разворачивает сцена: смотрящего влево отражаем слева, смотрящего
 * вправо — справа. Спрашиваем у каждой стороны свою линию: поставь
 * босса, нарисованного влево, рядом с бойцом, нарисованным вправо, —
 * и общий ответ развернул бы спиной одного из них.
 */
function faceEachOther() {
  ["left", "right"].forEach(function (side) {
    var looks = facingOf(scene[side]);
    mirrored[side] = side === "left" ? looks === "left" : looks !== "left";
    var key = document.getElementById(side + "-flip");
    if (key) key.classList.toggle("secondary", !mirrored[side]);
  });
}

function flip(side) {
  mirrored[side] = !mirrored[side];
  var key = document.getElementById(side + "-flip");
  key.classList.toggle("secondary", !mirrored[side]);
}

function start(data) {
  ARMED = data;
  var canvas = el("armed-canvas");
  var ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = SCENE.width * ratio;
  canvas.height = SCENE.height * ratio;
  canvas.style.width = "100%";
  canvas.getContext("2d").scale(ratio, ratio);

  ["left", "right"].forEach(function (side) {
    var picker = el(side + "-kit");
    [["Снаряжение игрока", ARMED.kits || []],
     ["Рейд", ARMED.raids || []]].forEach(function (pair) {
      if (!pair[1].length) return;
      var group = document.createElement("optgroup");
      group.label = pair[0];
      pair[1].forEach(function (kit) {
        group.appendChild(option(kit.code, kit.title));
      });
      picker.appendChild(group);
    });
    // Справа по умолчанию ставим второе снаряжение, а не первое:
    // стенд затем и нужен, чтобы видеть две разные линии рядом
    var all = allLines();
    picker.value = all[side === "left" ? 0 : Math.min(1, all.length - 1)].code;
    picker.addEventListener("change", function () {
      pickKit(side);
    });
    pickKit(side);
    var key = document.getElementById(side + "-flip");
    key.classList.toggle("secondary", !mirrored[side]);
    key.addEventListener("click", function () {
      flip(side);
    });
  });

  el("who").addEventListener("change", function () {
    scene.who = el("who").value;
    pickRows();
    aimRow();
    listStrips();
  });
  el("what").addEventListener("change", aimRow);
  el("zone").addEventListener("change", aimRow);
  el("hand").addEventListener("change", aimRow);
  el("speed").addEventListener("change", function () {
    scene.speed = Number(el("speed").value) || 1;
  });
  el("play").addEventListener("click", function () {
    scene.playing = !scene.playing;
    el("play").textContent = scene.playing ? "▶ Играть" : "⏸ Пауза";
  });
  el("back").addEventListener("click", function () {
    scene.playing = false;
    el("play").textContent = "⏸ Пауза";
    var row = rowNow();
    if (!row) return;
    scene.step = (scene.step + row.frames.length - 1) % row.frames.length;
  });
  el("next").addEventListener("click", function () {
    scene.playing = false;
    el("play").textContent = "⏸ Пауза";
    var row = rowNow();
    if (!row) return;
    scene.step = (scene.step + 1) % row.frames.length;
  });

  scene.frame = requestAnimationFrame(tick);
}

fetch("api/armed")
  .then(function (answer) {
    if (!answer.ok) throw new Error("сервер отказал: " + answer.status);
    return answer.json();
  })
  .then(start)
  .catch(function (error) {
    el("armed-note").textContent = "Макет не собрался: " + error.message;
  });
