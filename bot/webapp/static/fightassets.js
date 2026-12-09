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
// **И говорим, когда размен уже есть чем нарисовать** (`roundReady`).
// У вооружённой линии полосы догоняют при открытой сцене, а первый
// размен приходит сразу: проиграй его тогда — и он пройдёт стойкой,
// то есть не покажется вовсе.
//
// **Кэш по адресу.** Повторный опрос, переоткрытие панели и реплей того
// же боя не должны качать один и тот же атлас дважды.

// Сколько линий образов берём на один бой. В дуэли их ровно две, и
// третья означала бы ошибку в вызове, а не щедрость
var LINES_PER_FIGHT = 2;

// Что нужно для первого размена, а что догоняет. `move` первым: без
// стойки сцену нельзя показать вообще
var CRITICAL_SETS = ["move", "attack", "hit", "block"];
var LATE_SETS = ["dodge"];

// Ряд стойки. Его картинка нужна до первого кадра всегда: с него
// начинается любая сцена, и ею же подменяется ряд, который ещё едет
var STANCE_ROW = "stance_reference";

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
  // Адреса, на которых загрузка уже споткнулась. Нужны тому, кто
  // спрашивает «можно ли играть размен»: полоса, не приехавшая совсем,
  // ответ держать не должна — иначе один битый адрес останавливал бы
  // бой навсегда. Новая попытка эту отметку снимает: пока она в пути,
  // полосу снова ждут
  var failed = {};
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
    delete failed[url];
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
        failed[url] = true;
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

  // Набор едет полосами по ряду или одной картинкой на всё
  function perRow(line, name) {
    var set = manifests[line].sets[name];
    return !!(set && set.urls);
  }

  // Что грузим до первого кадра.
  //
  // Стойку всегда: с неё сцена начинается, и ею же подменяется ряд,
  // который ещё в пути. Остальное — только то, что едет одной
  // картинкой на набор.
  //
  // **Критический путь не имеет права расти с числом рядов.** У
  // кулачной линии размен — это четыре атласа: в каждом все пять зон
  // разом. У вооружённой линии те же четыре набора едут дюжиной полос
  // по 2172×724 — полосы рисуют и перевыпускают по одной, и склеивать
  // их в общий атлас значило бы пересобирать его на каждую правку.
  // Ждать все двенадцать перед открытием сцены — это держать игрока
  // перед прелоадером на десятки мегабайт, да ещё и падать от любой
  // одной не приехавшей. Поэтому они догоняют при открытой сцене, а
  // пока ряда нет, боец стоит в стойке.
  function criticalUrls(line) {
    var out = [];
    if (manifests[line].sets.move) {
      // Ряда стойки может не оказаться только у битого манифеста. Нулевой
      // ряд тогда честнее отрицательного: так грузится хоть что-то
      var stand = rowIndex(line, "move", STANCE_ROW);
      out.push(atlasUrl(line, "move", stand < 0 ? 0 : stand));
    }
    CRITICAL_SETS.forEach(function (name) {
      if (!manifests[line].sets[name] || perRow(line, name)) {
        return;
      }
      var url = atlasUrl(line, name);
      if (out.indexOf(url) < 0) {
        out.push(url);
      }
    });
    return out;
  }

  // Картинки перечисленных наборов. Повторы отсеет `once`: стойка уже
  // приехала
  function setUrls(line, names) {
    var out = [];
    names.forEach(function (name) {
      sheetUrls(line, name).forEach(function (url) {
        if (out.indexOf(url) < 0) {
          out.push(url);
        }
      });
    });
    return out;
  }

  // То же для обоих участников разом
  function urlsOf(names) {
    var out = [];
    for (var i = 0; i < wanted.length; i += 1) {
      setUrls(wanted[i], names).forEach(function (url) {
        if (out.indexOf(url) < 0) {
          out.push(url);
        }
      });
    }
    return out;
  }

  function loadUrls(urls) {
    return Promise.all(
      urls.map(function (url) {
        return once(url, function () {
          return loadImage(url);
        });
      }),
    );
  }

  // Заказ с одним повтором. Публичный домен бакета душит частые
  // запросы, и полоса может не приехать с первого раза; повтор
  // заказывает только непришедшее — удачи лежат в кэше, неудачи в нём
  // не задерживаются
  function wave(urls) {
    return loadUrls(urls).catch(function (first) {
      return loadUrls(urls).catch(function () {
        throw first;
      });
    });
  }

  // Какой ряд отвечает за эту зону или состояние. Снаружи это `row`,
  // внутри нужен тот же ответ: стойку загрузчик ищет сам
  function rowIndex(line, name, what) {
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
        jobs.push(loadUrls(criticalUrls(wanted[i])));
      }
      return Promise.all(jobs);
    },

    // Остальное догоняет уже при открытой сцене. Одна не приехавшая
    // полоса не имеет права уронить бой: её ряд покажется стойкой, а
    // прочие приедут — поэтому ждём все и жалуемся один раз.
    //
    // **Двумя волнами, а не одним заказом.** Полос у вооружённой пары
    // под тридцать, и браузер тянет их все разом, деля канал на всех:
    // полоса, которой ждёт первый удар, приезжала тогда вместе с
    // уворотами — а те понадобятся много позже. Сперва размен, потом
    // увороты
    finish: function () {
      var trouble = null;
      return wave(urlsOf(CRITICAL_SETS))
        .catch(function (error) {
          // Первая волна споткнулась — вторую это не отменяет: увороты
          // к замаху отношения не имеют. Жалобу придержим до конца
          trouble = error;
        })
        .then(function () {
          return wave(urlsOf(LATE_SETS));
        })
        .then(function () {
          if (trouble) {
            throw trouble;
          }
        });
    },

    // Доля готовности для прелоадера: фон плюс критический путь обоих
    progress: function () {
      var need = 1;
      var have = scene && atlases[sceneUrl()] ? 1 : 0;
      for (var i = 0; i < wanted.length; i += 1) {
        if (!manifests[wanted[i]]) {
          continue;
        }
        var urls = criticalUrls(wanted[i]);
        need += urls.length;
        for (var j = 0; j < urls.length; j += 1) {
          if (atlases[urls[j]]) {
            have += 1;
          }
        }
      }
      return have / need;
    },

    ready: function () {
      return this.progress() >= 1;
    },

    // Есть ли чем нарисовать размен: приехали ли шаг, замах, реакция и
    // блок обоих бойцов.
    //
    // Критический путь вооружённой линии — одна стойка; остальные
    // полосы догоняют при открытой сцене. Первый размен приходит ровно
    // в эту секунду, и рисовать его нечем: недостающий ряд сцена
    // подменяет стойкой, и со стороны это выглядело поломкой — бойцы
    // сошлись, а удара нет. Он и правда не показывался: ход
    // проигрывался в то время, когда его нечем показать. Поэтому
    // карточка держит ход в очереди, пока здесь не станет правдой, и
    // спрашивает каждый кадр.
    //
    // Увороты сюда не входят: их ряд подменяется стойкой, первый
    // уворот случается не на первом ходу, и ждать его полосу значило
    // бы держать весь бой ради кадров, которые могут не понадобиться
    // вовсе.
    //
    // Не приехавшая совсем полоса ответ не держит: попытка была, её
    // ряд остаётся стойкой — иначе один битый адрес останавливал бы
    // бой навсегда
    roundReady: function () {
      for (var i = 0; i < wanted.length; i += 1) {
        if (!manifests[wanted[i]]) {
          return false;
        }
      }
      var urls = urlsOf(CRITICAL_SETS);
      for (var j = 0; j < urls.length; j += 1) {
        if (!atlases[urls[j]] && !failed[urls[j]]) {
          return false;
        }
      }
      return true;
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
      return rowIndex(line, name, what);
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
