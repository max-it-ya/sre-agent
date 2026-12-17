"""Детектор аномалий логов (T-32, ADR-035): своя реализация алгоритма Drain.

Drain строит дерево разбора глубины `depth`: число токенов и первые `depth-1` токенов задают ветку,
на листе лежат кластеры (шаблоны). Новую строку сравниваем с кластерами листа по доле совпавших
позиций; при совпадении не ниже `sim_threshold` обновляем кластер (расхождения превращаются в маску
`<*>`) иначе создаём новый. Аномалия — шаблон, которого не было на этапе обучения (warmup), и всплеск
частоты уже известного шаблона.

Реализация своя, без внешнего пакета `drain3`: поведение и интерфейс под контролем, лишней зависимости
в образе нет (AGENTS.md: без сторонних агентных фреймворков). Строки приходят уже санитизированными —
коллектор читает логи теми же инструментами, что и агенты.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

WILD = "<*>"
MAX_TOKENS = 64
MAX_TOKEN_LEN = 80

# «Переменные» токены: числа, hex, IP, UUID и длинные идентификаторы с цифрами. В ключ дерева идут как <*>.
_VAR = re.compile(
    r"^(?:"
    r"0x[0-9a-fA-F]+"
    r"|\d+"
    r"|\d{1,3}(?:\.\d{1,3}){3}"
    r"|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"|(?=[^\s]*\d)[^\s]{16,}"
    r")$"
)


def tokenize(line: str) -> list[str]:
    """Разбивает строку на токены: по пробелам, с ограничением числа и длины токенов."""
    toks = str(line).strip().split()
    if len(toks) > MAX_TOKENS:
        toks = toks[:MAX_TOKENS]
    return [t[:MAX_TOKEN_LEN] for t in toks]


def _key(tok: str) -> str:
    return WILD if _VAR.match(tok) else tok


@dataclass
class Cluster:
    id: int
    tokens: list[str]
    count: int = 1

    @property
    def template(self) -> str:
        return " ".join(self.tokens)


class Drain:
    """Минератор шаблонов. `add_line` возвращает (кластер, новый_ли?) или (None, False) для пустой строки."""

    def __init__(self, depth: int = 4, sim_threshold: float = 0.4, max_children: int = 100, max_clusters: int = 1000):
        self.depth = max(2, int(depth))
        self.sim = float(sim_threshold)
        self.max_children = max(2, int(max_children))
        self.max_clusters = max(1, int(max_clusters))
        self.root: dict = {"children": {}, "clusters": []}
        self.clusters: dict[int, Cluster] = {}
        self._next = 1

    def _leaf(self, tokens: list[str]) -> list[Cluster]:
        keys = [str(len(tokens))] + [_key(t) for t in tokens[: self.depth - 1]]
        node = self.root
        for k in keys:
            ch = node["children"]
            if k not in ch and len(ch) >= self.max_children:
                k = WILD
            node = ch.setdefault(k, {"children": {}, "clusters": []})
        return node["clusters"]

    def _similarity(self, tokens: list[str], cl: Cluster) -> float:
        same = sum(1 for a, b in zip(tokens, cl.tokens) if a == b or a == WILD or b == WILD)
        return same / len(tokens)

    def add_line(self, line: str) -> tuple[Cluster | None, bool]:
        tokens = tokenize(line)
        if not tokens:
            return None, False
        leaf = self._leaf(tokens)
        best, best_sim = None, -1.0
        for cl in leaf:
            s = self._similarity(tokens, cl)
            if s > best_sim:
                best, best_sim = cl, s
        if best is not None and best_sim >= self.sim:
            for i, tok in enumerate(tokens):
                if best.tokens[i] != tok:
                    best.tokens[i] = WILD
            best.count += 1
            return best, False
        if len(self.clusters) >= self.max_clusters:      # предел памяти: новое не заводим, старое не ломаем
            return best, False
        cl = Cluster(self._next, list(tokens))
        self._next += 1
        leaf.append(cl)
        self.clusters[cl.id] = cl
        return cl, True


@dataclass
class Anomaly:
    service: str
    kind: str                 # new_template | spike
    template: str
    count: int
    detail: str


class DrainDetector:
    """Состояние по каждому сервису: `warmup` кормлений учат шаблоны, дальше новые шаблоны и всплески — аномалии."""

    def __init__(self, depth: int = 4, sim_threshold: float = 0.4, warmup_feeds: int = 5, spike_factor: float = 4.0, max_clusters: int = 500):
        self.depth, self.sim = int(depth), float(sim_threshold)
        self.warmup = max(1, int(warmup_feeds))
        self.spike_factor = float(spike_factor)
        self.max_clusters = int(max_clusters)
        self.drains: dict[str, Drain] = {}
        self.known: dict[str, set[int]] = {}
        self.feeds: dict[str, int] = {}
        self.avg: dict[tuple[str, int], float] = {}

    def feed(self, service: str, lines: list[str]) -> list[Anomaly]:
        d = self.drains.setdefault(service, Drain(self.depth, self.sim, max_clusters=self.max_clusters))
        known = self.known.setdefault(service, set())
        self.feeds[service] = self.feeds.get(service, 0) + 1
        warmed = self.feeds[service] > self.warmup
        counts: dict[int, int] = {}
        for line in lines:
            cl, _is_new = d.add_line(line)
            if cl is not None:
                counts[cl.id] = counts.get(cl.id, 0) + 1
        out: list[Anomaly] = []
        for cid, cnt in counts.items():
            cl = d.clusters[cid]
            tmpl = cl.template[:240]
            if cid not in known:
                known.add(cid)
                if warmed:
                    out.append(Anomaly(service, "new_template", tmpl, cnt, f"новая структура лога: {tmpl}"))
                self.avg[(service, cid)] = float(cnt)
                continue
            base = self.avg.get((service, cid), 0.0)
            if warmed and base >= 1 and cnt >= 2 and cnt >= self.spike_factor * base:
                out.append(Anomaly(service, "spike", tmpl, cnt, f"всплеск шаблона ({cnt} строк против ~{base:.0f}): {tmpl}"))
            self.avg[(service, cid)] = base * 0.5 + cnt * 0.5
        return out
