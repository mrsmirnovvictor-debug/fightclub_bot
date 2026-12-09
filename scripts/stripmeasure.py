"""Разметка полос по силуэтам: где кончается один кадр и начинается другой.

Полоса — это шесть поз в одной картинке 2172×724, и ровная нарезка по
362 точки режет оружие: на широком замахе топор уходит в соседнюю
ячейку, на падении тело лежит поперёк границы. Здесь считается
настоящая разметка — по тому, где на полосе есть непрозрачные точки.

**Считаем по столбцам, а не по картинке.** Декодирует полосу браузер
(`scripts/stripalpha.js`) и отдаёт профиль: для каждого столбца первая
и последняя непрозрачные точки, сколько их всего и сколько в нижней
десятой доле кадра. Этого хватает на всё — на разрезы, на
прямоугольники и на опору, — а проверять такую геометрию можно без
единой картинки.

**Три числа на кадр.**

* **Разрез.** Между позами художник оставляет просвет. Ищем его рядом
  с ровной границей: столбец с наименьшим количеством точек в окне
  плюс-минус половина ячейки. Пустой просвет берём серединой — так
  разрез не липнет к краю фигуры.
* **Прямоугольник.** Плотная обводка того, что лежит между разрезами:
  от первого непрозрачного столбца до последнего, от самой верхней
  точки до самой нижней. Ничего не режет и ничего лишнего не несёт.
* **Опора.** Не нижний край полосы и не нижний край кадра, а пол, на
  котором боец стоит. Берём самую нижнюю строку, которую держат хотя
  бы несколько столбцов: подошвы широкие, а кончик клинка, свесившийся
  ниже ног, узкий — и опорой его считать нельзя.

После такой разметки запас под подошвами (`FOOT_PAD`) не нужен вовсе:
он был средним по двум экранам, а теперь у каждого кадра своя мерка.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Сколько столбцов должны кончаться на одной строке, чтобы считать её
# полом. Три — это уже не кончик клинка и не прядь волос
FLOOR_COLUMNS = 3

# В каком окне вокруг ровной границы искать просвет: половина ячейки в
# каждую сторону. Шире — и разрез уедет в соседнюю позу
CUT_WINDOW = 0.5


class MeasureError(Exception):
    """Полосу не обмерить: пустая, непонятная или не поделилась."""


@dataclass(frozen=True)
class Shot:
    """Один кадр полосы: прямоугольник и точка опоры в точках полосы."""

    x: int
    y: int
    w: int
    h: int
    # Где у этого кадра пол и где по нему проходит середина фигуры.
    # Обе в тех же точках полосы, что и прямоугольник
    floor: int
    middle: int

    @property
    def pivot_x(self) -> int:
        """Опора по горизонтали, считая от левого края прямоугольника."""
        return self.middle - self.x

    @property
    def pivot_y(self) -> int:
        """Опора по вертикали, считая от верхнего края прямоугольника.

        Плюс точка: пол — это нижний край строки, на которой стоят
        подошвы, а не её верх. Без этой точки боец висел бы над полом
        ровно на толщину последней строки — мелочь, но ровно такая же
        мелочь, из-за которой он висел над полом до обмера.
        """
        return self.floor - self.y + 1


def cuts_of(ink: list[int], frames: int) -> list[int]:
    """Где резать полосу на кадры. Возвращает `frames - 1` разрезов.

    Ровная граница — только подсказка, где искать: настоящий разрез
    стоит там, где между позами просвет. Пустой просвет берём его
    серединой, а если просвета нет вовсе — столбцом, в котором точек
    меньше всего: позы соприкоснулись, и резать всё равно надо.
    """
    width = len(ink)
    if frames < 2:
        return []
    if width < frames:
        raise MeasureError(f"полоса уже своих кадров: {width} точек")
    cell = width / frames
    window = max(1, int(cell * CUT_WINDOW))
    out: list[int] = []
    for number in range(1, frames):
        at = int(round(cell * number))
        low = max(0, at - window)
        high = min(width, at + window + 1)
        best = min(range(low, high), key=lambda one: (ink[one], abs(one - at)))
        if ink[best] == 0:
            # Пустых столбцов рядом может быть много: это и есть
            # просвет, и резать его надо посередине, а не по краю
            left = best
            while left > low and ink[left - 1] == 0:
                left -= 1
            right = best
            while right + 1 < high and ink[right + 1] == 0:
                right += 1
            best = (left + right) // 2
        out.append(best)
    return out


def floor_of(bot: list[int], low: int, high: int, columns: int = FLOOR_COLUMNS) -> int:
    """Нижняя строка, на которой стоит фигура. −1 — в куске пусто.

    Самая нижняя точка не годится: ниже подошв может свеситься кончик
    клинка или полы плаща, и опора уехала бы под пол. Берём самую
    нижнюю строку, которую держат хотя бы `columns` столбцов.
    """
    seen: dict[int, int] = {}
    for x in range(low, high):
        if bot[x] < 0:
            continue
        seen[bot[x]] = seen.get(bot[x], 0) + 1
    if not seen:
        return -1
    wide = [row for row, count in seen.items() if count >= columns]
    return max(wide) if wide else max(seen)


def shots_of(book: dict, frames: int) -> list[Shot]:
    """Кадры полосы: по прямоугольнику и опоре на каждый.

    `book` — профиль одной полосы, как его отдаёт `stripalpha.js`.
    """
    ink = book["ink"]
    top = book["top"]
    bot = book["bot"]
    feet = book["feet"]
    width = int(book["width"])
    if len(ink) != width:
        raise MeasureError("профиль не сходится с шириной полосы")

    edges = [0, *cuts_of(ink, frames), width]
    out: list[Shot] = []
    for number in range(frames):
        low, high = edges[number], edges[number + 1]
        filled = [x for x in range(low, high) if ink[x] > 0]
        if not filled:
            raise MeasureError(f"кадр {number + 1} пуст: резать нечего")
        x0, x1 = filled[0], filled[-1]
        y0 = min(top[x] for x in filled)
        y1 = max(bot[x] for x in filled)
        floor = floor_of(bot, low, high)
        # Подошвы: по ним и проходит середина фигуры. Нет их вовсе —
        # берём середину прямоугольника: это падение или замах, где
        # фигура уже не стоит
        soles = [x for x in range(low, high) if feet[x] > 0]
        # Середина считается по краям, а не по их полусумме нацело:
        # у фигуры шириной в сто двадцать точек разница в полточки, но
        # она вся уходит в одну сторону, и фигура стоит не по центру
        middle = (
            (soles[0] + soles[-1] + 1) // 2 if soles else (x0 + x1 + 1) // 2
        )
        out.append(
            Shot(
                x=x0,
                y=y0,
                w=x1 - x0 + 1,
                h=y1 - y0 + 1,
                floor=max(floor, y0),
                middle=min(max(middle, x0), x1),
            )
        )
    return out


def read_profiles(paths: list[Path]) -> dict[str, dict]:
    """Обмерить полосы браузером. Ключ — имя файла.

    Скачанные полосы — чужие данные, и трогаем мы их только как
    картинки: передаём пути аргументами и читаем ответ как JSON.
    """
    if not paths:
        return {}
    done = subprocess.run(
        ["node", str(ROOT / "scripts" / "stripalpha.js"), *[str(one) for one in paths]],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise MeasureError(f"полосы не прочитались: {done.stderr.strip()}")
    out: dict[str, dict] = {}
    for line in done.stdout.splitlines():
        if not line.strip():
            continue
        book = json.loads(line)
        out[book["file"]] = book
    return out


def fetch(url: str, into: Path) -> Path:
    """Скачать полосу в свою папку. Возвращает путь к файлу.

    Папка своя и пустая: скачанное — чужие данные, и класть их рядом
    со скриптами незачем.
    """
    from urllib.request import urlopen

    into.mkdir(parents=True, exist_ok=True)
    where = into / url.rsplit("/", 1)[-1]
    with urlopen(url, timeout=60) as answer:  # noqa: S310 - адрес из таблицы
        where.write_bytes(answer.read())
    return where


def gather(
    items: list[tuple[str, str, str, str]],
    into: Path,
    frames: int,
    download: bool = False,
) -> dict[str, list[Shot]]:
    """Обмерить полосы линии. Ключ ответа — тот же, что у полосы в таблице.

    `items` — по строке на полосу: ключ, папка в бакете, имя файла и
    его адрес. Папку повторяем и на диске: у охраны базы в наборах с
    пистолетом и с мечом есть одноимённые полосы, и в одной куче они
    затёрли бы друг друга.

    `download` — скачать то, чего нет на диске. Без него берём только
    лежащее: качать полдюжины мегабайт на каждый прогон незачем, а в
    сборке до бакета обычно и не дотянуться.

    Полосы, которой нет и которую не скачать, в ответе просто не
    будет: такой ряд уедет в манифест ровной сеткой, и манифест об
    этом честно скажет.
    """
    paths: dict[str, Path] = {}
    for key, folder, file, url in items:
        if not file:
            continue
        where = into / folder / file
        if not where.exists() and download:
            try:
                fetch(url, where.parent)
            except OSError as oops:
                say(f"не скачалось {url}: {oops}")
                continue
        if where.exists():
            paths[key] = where

    books = read_profiles(list(paths.values()))
    out: dict[str, list[Shot]] = {}
    for key, where in paths.items():
        book = books.get(where.name)
        if book is None:  # pragma: no cover - декодер пропустил файл
            say(f"не прочиталось: {where}")
            continue
        try:
            out[key] = shots_of(book, frames)
        except MeasureError as oops:
            say(f"{where.name}: {oops}")
    return out


def frame_body(
    shot: Shot, number: int, step: int, scale: float, hold: int
) -> dict:
    """Кадр манифеста из обмеренного: прямоугольник, размер и опора."""
    return {
        "id": f"{number}.{step}",
        "row": number,
        "frame": step,
        "rect": {"x": shot.x, "y": shot.y, "w": shot.w, "h": shot.h},
        "drawSize": {
            "w": round(shot.w * scale, 1),
            "h": round(shot.h * scale, 1),
        },
        # Опора — пол под подошвами этого кадра, а не край полосы: у
        # каждого кадра своя мерка, и общий запас больше не нужен
        "pivot": {
            "x": round(shot.pivot_x * scale, 1),
            "y": round(shot.pivot_y * scale, 1),
        },
        "ms": hold,
    }


def write_book(where: Path, book: dict) -> str:
    """Положить манифест рядом со статикой. Возвращает, что сделано.

    **Сетка не затирает обмеренное.** Сборка без полос (а это обычный
    запуск: до бакета дотягивается не всякая машина) пересчитывает все
    линии разом, и обмеренный манифест, попавший под такой прогон,
    молча становился бы сеточным. Один раз это уже случилось — кадры
    двух рейдовых линий пришлось доставать из коммита.

    Поэтому правило простое: разметку по силуэтам сеткой не заменяют.
    Всё остальное пишется как есть — обмеренное поверх сеточного,
    обмеренное поверх обмеренного.
    """
    import json

    where.parent.mkdir(parents=True, exist_ok=True)
    if where.exists() and not book.get("exact"):
        try:
            was = json.loads(where.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover - битый манифест
            was = {}
        if was.get("exact"):
            return "оставлен обмеренным"
    where.write_text(
        json.dumps(book, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return "по силуэтам" if book.get("exact") else "ровной сеткой"


def say(line: str) -> None:
    """Сказать в журнал обмера. Отдельной строкой, чтобы видеть ход."""
    print(line, file=sys.stderr)


__all__ = [
    "FLOOR_COLUMNS",
    "MeasureError",
    "Shot",
    "cuts_of",
    "fetch",
    "gather",
    "floor_of",
    "frame_body",
    "read_profiles",
    "say",
    "write_book",
    "shots_of",
]
