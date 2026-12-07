// Графика сцены боя: что грузить, в каком порядке и когда можно начинать.
//
// Загрузчик и только он: кадров он не рисует, событий не знает. Его дело —
// принести параметры сцены, манифесты участников и атласы, сказать, когда
// минимального набора хватает для первого кадра, и не уронить бой, если
// что-то из этого не приехало.
//
// **Грузим не всё.** Полный комплект класса — около 2,4 МиБ, классов
// четыре, и предзагружать их целиком нельзя: в бою участвуют двое, и
// только их образы нужны. Остальные два комплекта не нужны вовсе.
//
// **Грузим не сразу всё и у этих двоих.** Сперва то, без чего не
// показать первый кадр и первый размен — стойка, шаг, удар, реакция,
// блок, — и только потом увороты. Иначе прелоадер держит игрока лишнюю
// секунду ради кадров, которые понадобятся не в этом размене.
//
// **Кэш по адресу.** Повторный опрос, переоткрытие панели и реплей того
// же боя не должны качать один и тот же атлас дважды.

// Сколько линий образов берём на один бой. В дуэли их ровно две, и
// третья означала бы ошибку в вызове, а не щедрость
var LINES_PER_FIGHT = 2;

// Что нужно до первого кадра, а что догоняет. `move` первым: без стойки
// сцену нельзя показать вообще
var CRITICAL_SETS = ["move", "attack", "hit", "block"];
var LATE_SETS = ["dodge"];

function fightAssets(options) {
  var settings = options || {};
  var base = settings.base || "";
  // Загрузку json и картинок можно передать снаружи — так загрузчик
  // проверяется без браузера. По умолчанию работают настоящие
  // fetch и Image: подменять их обязан только стенд, не игра
  var fetchJson = settings.fetchJson || function (url) {
    // `no-cache` не значит «не кэшировать»: значит «спроси сервер, не
    // изменилось ли». Манифест весит полсотни килобайт и описывает
    // мегабайты картинок — лишняя проверка дешевле разъехавшейся
    // разбивки
    return fetch(url, { cache: "no-cache" }).then(function (answer) {
      if (!answer.ok) {
        throw new Error("не отдали " + url + ": " + answer.status);
      }
      return answer.json();
    });
  };
  var loadImage = settings.loadImage || function (url) {
    return new Promise(function (done, fail) {
      var image = new Image();
      // `crossOrigin` не ставим нарочно: атласы лежат в бакете, CORS на
      // нём не настроен, а обычной картинке он и не нужен — нужен был
      // бы только для чтения пикселей, чего сцена не делает
      image.onload = function () {
        done(image);
      };
      image.onerror = function () {
        fail(new Error("не приехала картинка " + url));
      };
      image.src = url;
    });
  };
  var statics = settings.statics || "static/fight/";

  var scene = null;
  var manifests = {};
  // Отпечаток манифеста. Им подписаны адреса его атласов: манифест и
  // картинки едут парой, и когда меняется разбивка, обязаны смениться
  // и адреса. Иначе выходит худшее из возможного — старая картинка,
  // разобранная по новым координатам: боец не исчезает, а едет
  // кусками, и причину в этом не угадать
  var stamps = {};
  var atlases = {};
  var waiting = {};
  var wanted = [];

  // Короткий отпечаток текста. Не криптография: нужно лишь, чтобы он
  // менялся при любой правке манифеста
  function stampOf(text) {
    var hash = 5381;
    for (var i = 0; i < text.length; i += 1) {
      hash = ((hash * 33) ^ text.charCodeAt(i)) >>> 0;
    }
    return hash.toString(36);
  }

  function signed(url, stamp) {
    return stamp ? url + "?v=" + stamp : url;
  }

  function sceneUrl() {
    return signed(base + scene.asset, stamps["\u0444\u043e\u043d"]);
  }

  function once(url, make) {
    // Один адрес — одна загрузка. Вторая попытка ждёт первую, а не
    // заводит свою: иначе переоткрытая панель качает всё заново
    if (atlases[url]) {
      return Promise.resolve(atlases[url]);
    }
    if (waiting[url]) {
      return waiting[url];
    }
    waiting[url] = Promise.resolve(make()).then(
      function (image) {
        atlases[url] = image;
        delete waiting[url];
        return image;
      },
      function (error) {
        // Неудачу не кэшируем: по кнопке «ещё раз» загрузка должна
        // пойти заново, а не вернуть вчерашнюю ошибку
        delete waiting[url];
        throw error;
      },
    );
    return waiting[url];
  }

  // Картинка набора: у кулачных линий одна на весь набор, у
  // вооружённых — своя на каждый ряд. Полосы с оружием рисуют и
  // перевыпускают по одной, и склеивать их в общий атлас значило бы
  // пересобирать его на каждую правку
  function atlasUrl(line, name, row) {
    var set = manifests[line].sets[name];
    if (set.urls) {
      // Адрес ряда уже полный: он ведёт в свою папку бакета, и база
      // сцены к нему не прибавляется
      return signed(set.urls[row || 0], stamps[line]);
    }
    // Путь в манифесте относительный нарочно: адрес бакета живёт в
    // `bot.game.art`, и база приходит оттуда. Отпечаток манифеста —
    // подпись к этому адресу: перерисовали бойца, сменился манифест,
    // сменился и адрес его картинок
    return signed(base + set.url, stamps[line]);
  }

  // Сколько картинок у набора: одна или по одной на ряд
  function sheetUrls(line, name) {
    var set = manifests[line].sets[name];
    if (!set) {
      return [];
    }
    if (!set.urls) {
      return [atlasUrl(line, name)];
    }
    var out = [];
    for (var i = 0; i < set.urls.length; i += 1) {
      out.push(atlasUrl(line, name, i));
    }
    return out;
  }

  function loadSets(line, names) {
    var jobs = [];
    names.forEach(function (name) {
      sheetUrls(line, name).forEach(function (url) {
        jobs.push(
          once(url, function () {
            return loadImage(url);
          }),
        );
      });
    });
    return Promise.all(jobs);
  }

  return {
    // Параметры сцены и манифесты участников. Их немного, они лежат в
    // статике приложения и грузятся с его же origin: json через fetch
    // упёрся бы в CORS бакета
    open: function (lines) {
      if (!lines || !lines.length) {
        return Promise.reject(new Error("некого выводить на сцену"));
      }
      if (lines.length > LINES_PER_FIGHT) {
        return Promise.reject(
          new Error("на бой берут не больше " + LINES_PER_FIGHT + " линий"),
        );
      }
      wanted = lines.slice();
      var jobs = [fetchJson(statics + "background.json")];
      for (var i = 0; i < lines.length; i += 1) {
        jobs.push(fetchJson(statics + lines[i] + "/manifest.json"));
      }
      return Promise.all(jobs).then(function (answers) {
        scene = answers[0];
        stamps["\u0444\u043e\u043d"] = stampOf(JSON.stringify(scene));
        for (var j = 0; j < wanted.length; j += 1) {
          manifests[wanted[j]] = answers[j + 1];
          stamps[wanted[j]] = stampOf(JSON.stringify(answers[j + 1]));
        }
        return scene;
      });
    },

    // Критический путь: фон и то, без чего не показать размен. Сцену
    // открываем по готовности именно этого
    prepare: function () {
      var jobs = [
        once(sceneUrl(), function () {
          return loadImage(sceneUrl());
        }),
      ];
      for (var i = 0; i < wanted.length; i += 1) {
        jobs.push(loadSets(wanted[i], CRITICAL_SETS));
      }
      return Promise.all(jobs);
    },

    // Остальное догоняет уже при открытой сцене
    finish: function () {
      var jobs = [];
      for (var i = 0; i < wanted.length; i += 1) {
        jobs.push(loadSets(wanted[i], LATE_SETS));
      }
      return Promise.all(jobs);
    },

    // Доля готовности для прелоадера: фон плюс критические наборы обоих
    progress: function () {
      var need = 1 + wanted.length * CRITICAL_SETS.length;
      var have = scene && atlases[sceneUrl()] ? 1 : 0;
      for (var i = 0; i < wanted.length; i += 1) {
        if (!manifests[wanted[i]]) {
          continue;
        }
        for (var j = 0; j < CRITICAL_SETS.length; j += 1) {
          if (atlases[atlasUrl(wanted[i], CRITICAL_SETS[j])]) {
            have += 1;
          }
        }
      }
      return have / need;
    },

    ready: function () {
      return this.progress() >= 1;
    },

    scene: function () {
      return scene;
    },

    // Кадр из манифеста: набор, ряд, номер. Логический размер и якорь
    // берутся отсюда же — подменять их размером обрезанной картинки
    // нельзя, кадр тогда поедет
    frame: function (line, name, row, number) {
      var book = manifests[line];
      if (!book || !book.sets[name]) {
        return null;
      }
      var frames = book.sets[name].frames;
      for (var i = 0; i < frames.length; i += 1) {
        if (frames[i].row === row && frames[i].frame === number) {
          return frames[i];
        }
      }
      return null;
    },

    // Какой ряд отвечает за эту зону или состояние.
    //
    // У вооружённых линий рядов меньше, чем зон: голова с корпусом
    // показываются одним замахом, живот с поясом другим. Перевод
    // лежит в манифесте (`rowAlias`), а не в странице: вторая такая
    // таблица однажды разошлась бы с первой, и удар в пояс
    // показывался бы ударом в голову
    row: function (line, name, what) {
      var book = manifests[line];
      if (!book) {
        return -1;
      }
      var rows = book.rowMap[name] || [];
      var found = rows.indexOf(what);
      if (found < 0 && book.rowAlias && book.rowAlias[what]) {
        found = rows.indexOf(book.rowAlias[what]);
      }
      return found;
    },

    // Куда смотрит фигура на картинках этой линии. Кулачные нарисованы
    // вправо, вооружённые влево — сцена разворачивает бойца к сопернику
    facing: function (line) {
      var book = manifests[line];
      return (book && book.facing) || "right";
    },

    timing: function (line, name) {
      var book = manifests[line];
      return book && book.timingMs ? book.timingMs[name] : undefined;
    },

    atlas: function (line, name, row) {
      if (!manifests[line] || !manifests[line].sets[name]) {
        return undefined;
      }
      return atlases[atlasUrl(line, name, row)];
    },

    // Картинка фона. Лежит отдельно от наборов: она одна на бой и
    // нарезки у неё нет
    backdrop: function () {
      return scene ? atlases[sceneUrl()] : undefined;
    },

    // Описание набора без кадров: сколько в нём рядов и столбцов.
    // Рендереру нужны столбцы — по ним он считает номер кадра
    sheet: function (line, name) {
      var book = manifests[line];
      return book && book.sets ? book.sets[name] : undefined;
    },

    // Сколько атласов уже в памяти. По нему видно, что кэш работает
    loaded: function () {
      return Object.keys(atlases).length;
    },

    lines: function () {
      return wanted.slice();
    },
  };
}
