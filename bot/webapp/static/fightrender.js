// Сцена кулачного боя: раскадровка и отрисовка.
//
// Здесь две разные вещи, и они нарочно разделены.
//
// `fightStage` — раскадровка. Чистая логика времени: получив события
// от `fightQueue`, она отвечает на вопрос «в какой позе каждый боец в
// момент t, где он стоит, сколько у него здоровья на экране и какая
// надпись висит». Ни canvas, ни картинок она не знает, поэтому
// проверяется на node без браузера — а проверять тут есть что: окно
// контакта, сорванный блок в два этапа, контрудар без лишнего отхода,
// нокаут в конце.
//
// `drawStage` — отрисовка. Тонкий слой: берёт позу у раскадровки, кадр
// у загрузчика и кладёт его на canvas. Арифметики в ней нет нарочно:
// всё, что можно посчитать, посчитано выше.
//
// **Источник истины — сервер.** Раскадровка не считает урон и не
// решает исходов: здоровье она берёт из событий, а не вычитает сама.

// Насколько боец сходится с противником на удар. Якоря фона стоят в
// 200 логических единицах друг от друга — это дистанция стойки, с неё
// кулаком не достать
var REACH = 62;

// Сколько висит надпись о приёме. Меньше — не прочитать, больше —
// догоняет следующий удар
var BADGE_MS = 800;

// Чем подписываем событие, если сервер не назвал приёма. Приём
// назван — показываем его: «Железная защита» говорит больше, чем
// «блок». Не назван — слово, иначе защита проходит молча
var PLAIN_WORDS = {
  block: "блок",
  dodge: "уворот",
  counter: "контрудар",
};

// Цвет числа здоровья. Обычный удар синим, критический красным,
// лечение зелёным: цвет читается быстрее, чем знак и размер
var HIT_COLOUR = "#58a6ff";
var CRIT_COLOUR = "#ff4d4d";
var HEAL_COLOUR = "#5bc87a";

// Размеры подписей в логических единицах сцены. На телефоне сцена
// ужимается до ширины экрана, и то, что на макете читалось, в бою
// оказывалось мелким
// Цвет подписи события. Синий — тот же, что у обычного удара: это
// подписи одного ряда, и разнобой в цветах читался бы как разница по
// смыслу, которой нет. Догадку сцены красим тем же тоном, но
// приглушённо
var BADGE_COLOUR = "#58a6ff";
var BADGE_GUESS_COLOUR = "#3f6d9e";

var HUD_FONT = 18;
var BADGE_FONT = 20;
var DAMAGE_FONT = 24;
var CRIT_FONT = 30;

// Как зона удара превращается в ряд уворота. В движке у уворота зоны
// нет вовсе: он либо случился, либо нет. Это чистая презентация —
// от удара в голову уходят верхом, от удара в ноги подскакивают
var DODGE_ROWS = {
  head: "upper",
  chest: "upper",
  belly: "body",
  belt: "body",
  legs: "legs",
};

// Ряд стойки, шага и нокаута в наборе move
var STANCE_ROW = "stance_reference";
var STEP_ROW = "step";
var KO_ROW = "ko";

function fightStage(options) {
  var settings = options || {};
  // Тайминги спрашиваем у манифеста бойца: они лежат рядом с кадрами и
  // меняются вместе с ними
  var timing = settings.timing;
  // Спокойный режим: человек попросил систему не анимировать. Позы
  // остаются, но без плавности и покачивания
  var calm = !!settings.calm;

  var left = null;
  var right = null;
  var clock = 0;
  // Когда закончится уже расставленное. Новые события встают за этим
  var cursor = 0;
  var pending = null;
  // Стоит ли следующий удар продолжать с дистанции удара: парный хват
  // бьёт дважды за один заход
  var linked = false;
  // Докуда достаёт ответ соперника на уже выложенные удары размена.
  // Конец размена не может быть раньше: иначе итог хода выложится
  // поверх недоигранной реакции
  var owed = 0;
  var tracks = { left: [], right: [] };
  var drops = [];
  var badges = [];
  var fallen = {};
  // Когда боец остался с нулём здоровья. От этого мига и падает, а не
  // от конца хода: после смертельного удара в ходу стоят ещё пропуски
  // и прочее, и ждать их — значит показывать, как убитый стоит с нулём
  var downAt = {};
  var finished = false;

  // Какое здоровье показываем в этот момент. Вынесено отдельно: тем же
  // счётом пользуется сверка с сервером, а часы она трогать не должна
  function hpAt(side, when) {
    var fighter = side === "left" ? left : right;
    var shown = fighter ? fighter.hp : 0;
    for (var i = 0; i < drops.length; i += 1) {
      if (drops[i].side === side && when >= drops[i].at) {
        shown = drops[i].hp;
      }
    }
    return shown;
  }

  function sideOf(id) {
    if (left && left.id === id) return "left";
    if (right && right.id === id) return "right";
    return null;
  }

  function other(side) {
    return side === "left" ? "right" : "left";
  }

  function ms(name) {
    var found = timing ? timing[name] : undefined;
    // Тайминга нет — лучше заметная заминка, чем нулевая длительность:
    // кадр с нулём длины не покажется вообще
    return typeof found === "number" ? found : 300;
  }

  function lay(side, from, to, set, row, travel, hand) {
    if (to <= from) {
      return;
    }
    tracks[side].push({
      from: from, to: to, set: set, row: row,
      // Куда ехать: 0 — свой якорь, 1 — вплотную к противнику
      travel: travel || null,
      // Какой рукой бьёт: 0 — основной, 1 — второй. У парного хвата
      // удар левой нарисован отдельной полосой
      hand: hand || 0,
    });
  }

  function drop(at, side, hp, damage, critical, healing) {
    if (hp <= 0 && downAt[side] === undefined) {
      downAt[side] = at;
    }
    drops.push({
      at: at, side: side, hp: hp, damage: damage, critical: !!critical,
      // Лечение — такое же изменение здоровья, как урон, и показывать
      // его надо так же. Иначе человек жмёт приём на трёх очках
      // здоровья и не видит ничего
      healing: !!healing,
    });
  }

  function badge(at, side, text, assumed) {
    if (!text) {
      return;
    }
    badges.push({
      at: at, until: at + BADGE_MS, side: side, text: text,
      assumed: !!assumed,
    });
  }

  /** Расставить один удар: замах атакующего плюс то, чем он кончился.
   *
   * `chained` — боец уже стоит вплотную: это второй удар того же
   * размена, и подходить заново незачем. `more` — за этим ударом
   * идёт следующий его же, и расходиться между ними нельзя.
   *
   * **Парный хват бьёт дважды за один заход.** Подошёл, ударил,
   * ударил, отошёл. Пока каждый удар был своим заходом, боец при
   * двух оружиях бегал туда-сюда дважды за ход — на экране это
   * читалось как два отдельных боя подряд.
   */
  function strike(attack, answers, chained, more) {
    var hitter = sideOf(attack.attacker);
    var taker = sideOf(attack.defender);
    if (!hitter || !taker) {
      return;
    }

    var t0 = cursor;
    var approach = chained ? 0 : ms("approach");
    var swing = ms("attack");
    var contact = t0 + approach + ms("contact");
    var swingEnd = t0 + approach + swing;
    var zone = attack.zone || "chest";
    // Первый удар размена идёт основной рукой, второй — второй.
    // Номера руки в журнале нет: порядок ударов в ходу и есть порядок
    // рук, и считать его иначе значило бы заводить второй источник
    var hand = chained ? 1 : 0;

    lay(hitter, t0, t0 + approach, "move", STEP_ROW, { from: 0, to: 1 });
    lay(hitter, t0 + approach, swingEnd, "attack", zone, { from: 1, to: 1 },
      hand);
    badge(t0 + approach, hitter, attack.ability);

    var mine = swingEnd + ms("retreat");
    var theirs = swingEnd;
    var counter = null;

    for (var i = 0; i < answers.length; i += 1) {
      var answer = answers[i];
      if (answer.kind === "block") {
        // Защита стоит от начала замаха: выставлять её в момент удара
        // поздно, этого не увидеть. Сорванный блок держится дольше —
        // это сопротивление, а не промах
        var hold = answer.breaking ? ms("breakHold") : 0;
        var guardEnd = contact + hold + (answer.breaking ? 0 : ms("breakHold"));
        lay(taker, t0 + approach, guardEnd, "block", zone);
        badge(t0 + approach, taker, answer.ability || PLAIN_WORDS.block);
        theirs = Math.max(theirs, guardEnd);
      } else if (answer.kind === "hit") {
        // Пробитие доходит до тела позже: сперва сорвать защиту
        var when = contact + (answer.broken ? ms("breakHold") : 0);
        lay(taker, when, when + ms("hitReaction"), "hit", zone);
        drop(when, taker, answer.hp, answer.damage, answer.critical);
        theirs = Math.max(theirs, when + ms("hitReaction"));
      } else if (answer.kind === "dodge") {
        var row = DODGE_ROWS[zone] || "body";
        lay(taker, t0 + approach, t0 + approach + ms("dodge"), "dodge", row);
        badge(t0 + approach, taker, answer.ability || PLAIN_WORDS.dodge);
        theirs = Math.max(theirs, t0 + approach + ms("dodge"));
      } else if (answer.kind === "counter") {
        counter = answer;
      }
    }

    if (counter) {
      // Контрудар — ответ с той же дистанции. Расходиться и снова
      // сходиться между уворотом и ответом нельзя: это один обмен
      var from = theirs;
      var back = from + swing;
      lay(taker, from, back, "attack", counter.zone, { from: 1, to: 1 });
      // У контрудара своего названия приёма нет: в движке он к зоне не
      // привязан и зональную броню игнорирует. Подписываем словом, а
      // если и зону пришлось додумать — тусклее, чтобы не выдавать
      // презентацию за данные сервера
      badge(from, taker, counter.ability || PLAIN_WORDS.counter,
        counter.assumed_zone);
      var touch = from + ms("contact");
      // Пока соперник уходит и отвечает, бьющий стоит там, где ударил.
      // Без этой стойки у него в расписании дыра: боец прыгает к
      // своему якорю, получает сдачу там и «отходит» с чужого места
      lay(hitter, swingEnd, touch, "move", STANCE_ROW, { from: 1, to: 1 });
      lay(hitter, touch, touch + ms("hitReaction"), "hit", counter.zone,
        { from: 1, to: 1 });
      drop(touch, hitter, counter.hp, counter.damage, counter.critical);
      // Отходят оба, и защищавшийся — своим, более коротким отходом
      mine = Math.max(touch + ms("hitReaction"), back) + ms("retreat");
      lay(taker, back, back + ms("counterRetreat"), "move", STEP_ROW, {
        from: 1, to: 0,
      });
      theirs = back + ms("counterRetreat");
    }

    if (more) {
      // Второй удар идёт сразу за первым, и боец остаётся вплотную.
      // Ответ соперника на первый удар при этом никуда не девается:
      // он доигрывает своей дорожкой, а конец размена ждёт их обоих
      owed = Math.max(owed, theirs);
      cursor = swingEnd;
      return;
    }

    lay(hitter, mine - ms("retreat"), mine, "move", STEP_ROW, {
      from: 1, to: 0,
    });
    cursor = Math.max(mine, theirs, owed);
    owed = 0;
  }

  /** Выложить отложенный удар. `next` — что пришло следом.
   *
   * Удар ждёт своего исхода и потому выкладывается с опозданием на
   * одно событие. Этим же опозданием видно и следующий удар: если он
   * того же бойца, размен продолжается, и расходиться между ними
   * нельзя.
   */
  function flush(next) {
    if (!pending) {
      return;
    }
    var countered = false;
    for (var i = 0; i < pending.answers.length; i += 1) {
      if (pending.answers[i].kind === "counter") {
        countered = true;
      }
    }
    // Контрудар размен ломает: получивший сдачи отходит, и следующий
    // удар — это новый заход
    var more = Boolean(
      next && next.attacker === pending.attack.attacker && !countered
    );
    strike(pending.attack, pending.answers, pending.chained, more);
    linked = more;
    pending = null;
  }

  return {
    // Кто слева, кто справа. Порядок решает карточка: свой боец всегда
    // слева, и раскадровка его не переставляет
    cast: function (one, two) {
      left = one;
      right = two;
      return this;
    },

    // События от `fightQueue`, в их порядке. Замах и его исход
    // приходят вплотную, поэтому замах ждёт исхода, а не встаёт в
    // расписание один
    feed: function (events) {
      // Ходы приходят по опросу, а между ними в игре стоит кулдаун —
      // десятки секунд. Расписание за это время кончается, часы идут
      // дальше, и новый ход, поставленный от старого курсора, оказался
      // бы в прошлом: он проиграется мгновенно, человек увидит
      // дёрнувшиеся полосы вместо удара. Поэтому новое встаёт не
      // раньше текущего момента
      cursor = Math.max(cursor, clock);
      for (var i = 0; i < events.length; i += 1) {
        var event = events[i];
        if (event.kind === "attack") {
          flush(event);
          pending = { attack: event, answers: [], chained: linked };
        } else if (
          event.kind === "block" || event.kind === "hit" ||
          event.kind === "dodge" || event.kind === "counter"
        ) {
          if (pending) {
            pending.answers.push(event);
          }
        } else if (event.kind === "skip") {
          flush();
          // Бой уже решён: кто-то на полу. Пропуск хода в этот момент
          // — не событие, а остаток журнала, и ждать его незачем
          if (downAt.left === undefined && downAt.right === undefined) {
            badge(cursor, sideOf(event.attacker), "пропуск");
            cursor += ms("approach");
          }
        } else if (event.kind === "text") {
          flush();
          badge(cursor, sideOf(event.attacker), "удар", true);
          cursor += ms("approach");
        } else if (event.kind === "settle") {
          flush();
          // Сервер прислал итоговое здоровье хода. Сверяемся с ним, а
          // не только со своими ударами: лечение, яд и всё прочее
          // случается мимо разменов, и без этой сверки полоса остаётся
          // той, какой её оставил последний удар. Ставим на конец хода,
          // чтобы не опередить сам удар
          ["left", "right"].forEach(function (side) {
            var who = side === "left" ? left : right;
            if (!who) return;
            var told = event.hp[String(who.id)];
            if (told === undefined) return;
            var shown = hpAt(side, cursor);
            if (told !== shown) {
              drop(cursor, side, told, Math.abs(told - shown), false,
                told > shown);
            }
          });
          if (event.finished) {
            finished = true;
            var loser = null;
            if (event.winner && sideOf(event.winner)) {
              loser = other(sideOf(event.winner));
            }
            // На полу оказывается тот, у кого кончилось здоровье, а не
            // всякий, кого объявили проигравшим. Это не придирка: в
            // рейде и в групповом бою движок считает размены с гонгом
            // (`FATIGUE_WAVES`), и с тридцатой волны каждый размен
            // приходит «боем, который кончил судья» — с победителем по
            // очкам и обоими на ногах. Пока сцена верила слову
            // «кончен», боец падал в нокаут после каждого удара,
            // вставал и падал снова, с полной полосой здоровья.
            //
            // Про здоровье в ходе сказано: `hp_after` приходит с
            // каждым ходом. Нет его вовсе — старый журнал, и там
            // падаем по-прежнему: врать о нокауте он не может, у
            // дуэли судьи нет
            var lying = loser === "left" ? left : right;
            var hpLeft = lying && event.hp
              ? event.hp[String(lying.id)]
              : undefined;
            if (loser && (hpLeft === undefined || hpLeft <= 0)) {
              // Падение начинается от удара, который уронил, а не от
              // конца хода. Разом бьющие — исключение: там общее
              // контактное окно и согласованный итог, и нокаут
              // ставится на завершение группы, иначе второй удар
              // отменился бы визуально более ранним падением
              var struck = event.together ? undefined : downAt[loser];
              var from = struck === undefined
                ? cursor
                : struck + ms("hitReaction");
              lay(loser, from, from + ms("ko"), "move", KO_ROW);
              fallen[loser] = from + ms("ko");
              cursor = Math.max(cursor, from + ms("ko"));
            }
          }
        }
      }
      return this;
    },

    at: function (now) {
      clock = now;
      return this;
    },

    // Поза бойца на текущий момент: набор, ряд, номер кадра, сдвиг от
    // своего якоря и лежит ли он
    look: function (side, columns) {
      var track = tracks[side];
      var span = null;
      for (var i = 0; i < track.length; i += 1) {
        if (clock >= track[i].from && clock < track[i].to) {
          span = track[i];
        }
      }
      var down = fallen[side] !== undefined && clock >= fallen[side];
      if (!span) {
        if (down) {
          // Упавший остаётся лежать последним кадром нокаута
          return { set: "move", row: KO_ROW, frame: (columns || 6) - 1,
            shift: 0, fallen: true, hand: 0 };
        }
        // Вне своих отрезков боец стоит в стойке и дышит
        var period = ms("swayPeriod");
        var step = calm ? 0 : Math.floor(
          ((clock % period) / period) * (columns || 6)
        );
        return { set: "move", row: STANCE_ROW, frame: step, shift: 0,
          fallen: false, hand: 0 };
      }
      var span_length = span.to - span.from;
      var gone = (clock - span.from) / span_length;
      var cells = columns || 6;
      var frame = Math.min(cells - 1, Math.floor(gone * cells));
      var shift = 0;
      if (span.travel) {
        var path = span.travel.from +
          (span.travel.to - span.travel.from) * (calm ? 1 : gone);
        shift = path * REACH;
      }
      return { set: span.set, row: span.row, frame: frame, shift: shift,
        fallen: down, hand: span.hand || 0 };
    },

    // Здоровье, которое показываем. Снимается в момент контакта, а не
    // в начале удара: полоса не должна опускаться раньше попадания
    hp: function (side) {
      return hpAt(side, clock);
    },

    // Сервер сказал, сколько у бойца здоровья прямо сейчас. Принимаем
    // это, только когда всё расставленное доиграно: пока размен идёт,
    // опрос знает БУДУЩЕЕ — здоровье после удара, который ещё не
    // показан, — и верить ему значило бы ронять полосу раньше удара
    sync: function (side, hp) {
      if (typeof hp !== "number" || clock < cursor) {
        return false;
      }
      var shown = hpAt(side, clock);
      if (hp === shown) {
        return false;
      }
      drop(clock, side, hp, Math.abs(hp - shown), false, hp > shown);
      return true;
    },

    // Свежий урон — его показывают всплывающим числом
    damage: function (side) {
      for (var i = drops.length - 1; i >= 0; i -= 1) {
        var one = drops[i];
        if (one.side === side && clock >= one.at && clock < one.at + BADGE_MS) {
          return one;
        }
      }
      return null;
    },

    badge: function (side) {
      for (var i = badges.length - 1; i >= 0; i -= 1) {
        var one = badges[i];
        if (one.side === side && clock >= one.at && clock < one.until) {
          return one;
        }
      }
      return null;
    },

    // Доиграно ли всё расставленное: по этому карточка понимает, что
    // можно показать итог боя
    // Текущий момент. Нужен отрисовке: возраст надписи решает, какого
    // она размера, насколько всплыла и не пора ли ей таять
    now: function () {
      return clock;
    },

    done: function () {
      return clock >= cursor;
    },

    over: function () {
      return finished;
    },

    // Докуда расставлено расписание
    length: function () {
      return cursor;
    },

    cast_of: function (side) {
      return side === "left" ? left : right;
    },
  };
}

// Отрисовка одного кадра. Ничего не считает — берёт позу у
// раскадровки, кадр у загрузчика и кладёт на canvas
function drawStage(ctx, stage, assets, scene) {
  var floor = scene.floorY;
  var anchors = scene.fighterAnchors;

  ctx.clearRect(0, 0, scene.logicalSize.width, scene.logicalSize.height);
  var back = assets.backdrop();
  if (back) {
    ctx.drawImage(back, 0, 0, scene.logicalSize.width,
      scene.logicalSize.height);
  }

  ["left", "right"].forEach(function (side) {
    var who = stage.cast_of(side);
    if (!who) {
      return;
    }
    var book = assets.sheet(who.line, "move");
    var pose = stage.look(side, book ? book.columns : 6);
    book = assets.sheet(who.line, pose.set);
    if (!book) {
      return;
    }
    // Удар второй рукой нарисован своей полосой — там, где её
    // рисовали. Нет такого ряда — показываем удар основной рукой:
    // это честнее, чем не показать удар вовсе
    var want = pose.row;
    if (pose.hand && assets.row(who.line, pose.set, "left." + pose.row) >= 0) {
      want = "left." + pose.row;
    }
    var row = assets.row(who.line, pose.set, want);
    var frame = assets.frame(who.line, pose.set, row, pose.frame);
    // Картинку берём рядом: у вооружённых линий своя полоса на каждый
    // ряд, у кулачных одна на набор — за это отвечает загрузчик
    var set = assets.atlas(who.line, pose.set, row);
    if (!set || !frame) {
      // Полоса этого ряда ещё едет. У вооружённой линии их пятнадцать,
      // по одной на ряд, и ждать все перед открытием сцены значило бы
      // держать игрока перед прелоадером: ряды догоняют при открытой
      // сцене. Пока ряда нет, боец стоит в стойке — стоящий боец
      // честнее пропавшего
      var stand = assets.row(who.line, "move", STANCE_ROW);
      frame = assets.frame(who.line, "move", stand, 0);
      set = assets.atlas(who.line, "move", stand);
      if (!set || !frame) {
        return;
      }
    }

    // Боец смотрит на соперника: отражаем того, чья фигура на
    // картинках отвёрнута от него. Сегодня все линии нарисованы
    // вправо, и отражают правого; куда смотрит линия, знает её
    // манифест, а не эта строка — ошибку здесь видно сразу, бойцы
    // встают спиной друг к другу
    var mirror = (side === "right") !== (assets.facing(who.line) === "left");
    var home = anchors[side].x;
    // Куда идти и куда смотреть — разные вопросы. Сходятся бойцы
    // навстречу друг другу всегда, а отражают того, кто на своих
    // картинках отвёрнут: свяжи их одним знаком — и вооружённый боец
    // пошёл бы в замахе от соперника
    var x = home + (side === "right" ? -pose.shift : pose.shift);

    // Тень рисуем сами: в атласах её нет нарочно — она зависит от
    // позы, а не от кадра
    ctx.save();
    ctx.fillStyle = "#252835";
    ctx.beginPath();
    ctx.ellipse(x, floor + 2, pose.fallen ? 83 : 48, 5, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    ctx.save();
    ctx.translate(x, anchors[side].y);
    if (mirror) {
      // Зеркалим всю местную систему координат, а не картинку: иначе
      // якорь уедет вместе с кадром
      ctx.scale(-1, 1);
    }
    ctx.drawImage(
      set,
      frame.rect.x, frame.rect.y, frame.rect.w, frame.rect.h,
      -frame.pivot.x, -frame.pivot.y,
      frame.drawSize.w, frame.drawSize.h,
    );
    ctx.restore();
  });

  drawHud(ctx, stage, scene);
}

// ---------- комиксная надпись ----------
//
// Удар должен читаться как удар, а не как строчка в отчёте. Поэтому у
// надписей толстая тёмная обводка, тень из-под неё, лёгкий наклон и
// «выскок» в первый миг: буквы вылетают крупнее цели и сразу садятся
// на место. Дальше надпись всплывает и тает.

// Сколько длится выскок
var POP_MS = 170;
// На сколько надпись всплывает за свою жизнь
var RISE = 26;
// С какой доли жизни начинает таять
var FADE_FROM = 0.6;
// Наклон в радианах, около пяти градусов. Бойцы наклонены в разные
// стороны: так надписи не выглядят набором одинаковых штампов
var TILT = 0.085;
// Толщина обводки относительно кегля
var OUTLINE = 0.18;
var OUTLINE_COLOUR = "#10111a";
var SHADOW_COLOUR = "rgba(0, 0, 0, 0.55)";

// Размер в этот миг: вылетает крупнее цели и садится на место
function popScale(age) {
  if (age >= POP_MS) {
    return 1;
  }
  var t = Math.max(0, age) / POP_MS;
  // Две трети времени — разгон до перелёта, остаток — посадка
  return t < 0.62
    ? 0.55 + (1.18 - 0.55) * (t / 0.62)
    : 1.18 - 0.18 * ((t - 0.62) / 0.38);
}

function comicText(ctx, text, x, y, look) {
  var life = look.life || BADGE_MS;
  var age = Math.max(0, look.age);
  var gone = Math.min(1, age / life);
  // Таять начинает не сразу: надпись должна успеть прочитаться
  var fade = gone < FADE_FROM ? 1 : 1 - (gone - FADE_FROM) / (1 - FADE_FROM);
  var size = look.size;

  ctx.save();
  ctx.globalAlpha = Math.max(0, fade);
  // Всплывает замедляясь: рывок в начале, спокойный конец
  ctx.translate(x, y - RISE * Math.pow(gone, 0.6));
  ctx.rotate(look.tilt || 0);
  var scale = popScale(age);
  ctx.scale(scale, scale);
  ctx.textAlign = "center";
  ctx.font = "italic 900 " + size + "px sans-serif";

  // Обводка с тенью. Тень кладём от неё, а не от заливки: силуэт у
  // обводки шире, и тень получается от всей надписи, а не от букв
  ctx.lineJoin = "round";
  ctx.miterLimit = 2;
  ctx.lineWidth = size * OUTLINE;
  ctx.strokeStyle = OUTLINE_COLOUR;
  ctx.shadowColor = SHADOW_COLOUR;
  ctx.shadowOffsetX = 3;
  ctx.shadowOffsetY = 3;
  ctx.shadowBlur = 4;
  ctx.strokeText(text, 0, 0);

  // Заливка — без тени, иначе та удвоится и буквы замылятся
  ctx.shadowColor = "transparent";
  ctx.shadowOffsetX = 0;
  ctx.shadowOffsetY = 0;
  ctx.shadowBlur = 0;
  ctx.fillStyle = look.colour;
  ctx.fillText(text, 0, 0);
  ctx.restore();
}

// Сколько места между именем и остатком: вплотную они читаются как
// одно слово
var HUD_GAP = 12;

// Ширина строки. Вынесено, потому что на стенде холст поддельный:
// там `measureText` может не быть вовсе, и падать из-за этого нельзя
function textRoom(ctx, text) {
  if (!ctx.measureText) {
    // Грубая оценка на случай холста без измерения: лучше чуть
    // подрезать лишнего, чем наложить одно на другое
    return text.length * 9;
  }
  return ctx.measureText(text).width;
}

// Подрезать строку под отведённое место, добавив многоточие
function shorten(ctx, text, room) {
  if (room <= 0 || textRoom(ctx, text) <= room) {
    return text;
  }
  var cut = text;
  while (cut.length > 1 && textRoom(ctx, cut + "…") > room) {
    cut = cut.slice(0, -1);
  }
  return cut + "…";
}

// Имена и полосы здоровья. Стоят в сцене, а не над ней: ТЗ требует
// держать их внутри безопасной зоны фона, иначе на узком экране их
// срежет вместе с краями картинки
function drawHud(ctx, stage, scene) {
  var safe = scene.safeArea;
  var top = safe.top;
  // Плашка шире, чем нужно полосе: над ней стоят имя и остаток, а
  // шрифт вырос в полтора раза. На полутора сотнях они налезали друг
  // на друга, и «Растафарайчик 40/100» читался как «Растафарай40/100»
  var width = 200;
  var height = 10;

  ["left", "right"].forEach(function (side) {
    var who = stage.cast_of(side);
    if (!who) {
      return;
    }
    var mine = side === "left";
    var x = mine ? safe.left : safe.right - width;
    var hp = stage.hp(side);
    var full = who.maxHp || 1;
    var share = Math.max(0, Math.min(1, hp / full));

    ctx.save();
    ctx.fillStyle = "#15161c";
    ctx.fillRect(x, top, width, height);
    // Цвет полосы — по остатку, а не по тому, кто свой: человек должен
    // видеть опасность, а не симпатию
    ctx.fillStyle = share > 0.5 ? "#4caf50" : share > 0.25 ? "#e0a53a" : "#d2452f";
    ctx.fillRect(x, top, width * share, height);
    ctx.fillStyle = "#e8e8ea";
    ctx.font = HUD_FONT + "px sans-serif";
    // Остаток здоровья занимает своё место первым: его длина известна
    // и он важнее, а имя ужимается под то, что осталось. Прозвища
    // бывают любой длины, и подрезать надо по настоящей ширине букв,
    // а не по их числу
    var left = hp + "/" + full;
    var room = width - textRoom(ctx, left) - HUD_GAP;
    ctx.textAlign = mine ? "left" : "right";
    ctx.fillText(shorten(ctx, who.name, room), mine ? x : x + width, top - 7);
    ctx.textAlign = mine ? "right" : "left";
    ctx.fillText(left, mine ? x + width : x, top - 7);
    ctx.restore();

    // Свежий урон — числом у того, кто его получил
    var hurt = stage.damage(side);
    if (hurt) {
      comicText(
        ctx,
        (hurt.healing ? "+" : "−") + hurt.damage,
        scene.fighterAnchors[side].x,
        top + 46,
        {
          age: stage.now() - hurt.at,
          size: hurt.critical ? CRIT_FONT : DAMAGE_FONT,
          colour: hurt.healing
            ? HEAL_COLOUR
            : hurt.critical
              ? CRIT_COLOUR
              : HIT_COLOUR,
          // Критический наклонён сильнее: он и должен выбиваться
          tilt: (mine ? -1 : 1) * TILT * (hurt.critical ? 1.6 : 1),
        },
      );
    }

    // Подпись события — по середине шкалы своего бойца, а не над
    // фигурой: так сразу видно, чей это блок и чей уворот. Над
    // фигурами двое в размене сходятся вплотную, и подпись
    // оказывалась между ними, ничьей.
    //
    // Если зону додумала сцена, а не прислал сервер, подпись идёт
    // приглушённее: выдавать догадку за данные нельзя
    var said = stage.badge(side);
    if (said) {
      comicText(
        ctx,
        // Заглавными: так пишут в комиксах, и короткое слово набирает
        // вес, не прибавляя в кегле
        said.text.toUpperCase(),
        x + width / 2,
        // Ниже шкалы на высоту всплытия: надпись поднимается по ходу
        // жизни, и начни она вплотную к шкале — к концу наехала бы на
        // неё буквами
        top + height + BADGE_FONT + 4 + RISE,
        {
          age: stage.now() - said.at,
          life: said.until - said.at,
          size: BADGE_FONT,
          colour: said.assumed ? BADGE_GUESS_COLOUR : BADGE_COLOUR,
          tilt: (mine ? -1 : 1) * TILT,
        },
      );
    }
  });
}

