import { useState } from "react";
import {
  Activity, ArrowRight, ArrowUpRight, Check, ChevronDown, FileCheck02, Menu01, SearchLg, ShieldTick, XClose,
} from "@untitledui/icons";
import { Icon, Logo } from "../design/ui";
import IncidentDemo from "./IncidentDemo";
import "../design/landing.css";

const flow = [
  { icon: Activity, name: "Наблюдение", caption: "Замечает сбой", title: "Сервис снова перезапустился",
    text: "Наблюдатель проверяет состояние контейнеров по правилам команды. При повторных сбоях он открывает инцидент. Начать расследование можно и самому в чате." },
  { icon: SearchLg, name: "Следователь", caption: "Ищет причину", title: "Что было перед остановкой?",
    text: "Первый агент сопоставляет состояние сервиса с журналом событий. Он выдвигает до трёх версий и ищет в базе знаний регламенты, которые помогут их проверить." },
  { icon: ShieldTick, name: "Проверяющий", caption: "Сверяет факты", title: "Хватает ли доказательств?",
    text: "Второй агент получает наблюдения и версии следователя, ищет противоречия и выбирает наиболее обоснованную причину. Если сведений мало, он может оставить вопрос открытым." },
  { icon: FileCheck02, name: "Ваше решение", caption: "План действий", title: "Что можно сделать безопасно?",
    text: "В отчёте видны вывод и следующие шаги. Автоматическое расследование только читает данные. В чате можно запросить действие, просмотреть заявку и принять или отклонить её по правилам команды." },
];
const comparison = [
  ["Собрать логи и проверить контейнеры", "Сводка событий и состояния сервисов"],
  ["Перебрать возможные причины", "Версии с доказательствами и замечаниями второго агента"],
  ["Найти нужный раздел инструкции", "Ссылки на найденные разделы регламентов"],
  ["Составить план восстановления", "План проверок и заявка на действие, если оно нужно"],
];
const details = [
  ["Откуда берутся ответы?", "Поиск по базе знаний (RAG) находит подходящие фрагменты загруженных документов. Ссылки в ответе ведут на страницу или раздел. Если подходящих данных нет, агент сообщает об этом."],
  ["К чему у агента есть доступ?", "Через собственный MCP-сервер агент получает разрешённые инструменты для чтения логов, проверки контейнеров и создания заявок. Список доступных операций зависит от роли и настроек проекта."],
  ["Кто разрешает изменения?", "По умолчанию человек проверяет заявку в разделе «Подтверждения». Сервер проверяет права и необходимые подписи. Администратор может отдельно включить автоматическое подтверждение некоторых действий или свободный режим."],
  ["Что запоминается между чатами?", "Личные и общие записи сохраняются после подтверждения. В «Памяти» можно исправить запись, удалить её или продлить срок. Просроченные сведения исключаются из новых ответов."],
];
const start = [
  ["Войдите через Telegram", "Если у вас есть доступ к проекту, откройте бота по ссылке или QR-коду и выберите код со страницы входа."],
  ["Опишите симптом в чате", "Например, «Почему сервис перезапускается? Проверь последние ошибки и покажи источники»."],
  ["Проверьте выводы", "Откройте источники, изучите план и уточните детали. Если появилась заявка, проверьте действие перед подтверждением."],
];

function Workflow() {
  const [selected, select] = useState(0);
  return <section id="workflow" className="lp-section lp-wrap">
    <div className="lp-kicker">Как это работает</div>
    <h2>От сигнала до решения</h2>
    <div className="lp-flow" role="group" aria-label="Как агенты разбирают сбой">
      {flow.map(({ icon: Glyph, name, caption }, i) => <button key={name}
        aria-controls="lp-explanation" aria-pressed={i === selected} onClick={() => select(i)}>
        <span><Glyph size={24} /></span><b>{name}</b><small>{caption}</small>
      </button>)}
    </div>
    <div id="lp-explanation" aria-live="polite">
      <h3>{flow[selected].title}</h3><p key={selected}>{flow[selected].text}</p>
    </div>
  </section>;
}

type Props = { signedIn: boolean; dark: boolean; toggleTheme: () => void };
export default function Landing({ signedIn, dark, toggleTheme }: Props) {
  const [open, setOpen] = useState(false);
  const target = signedIn ? "/#/" : "/auth";
  const label = signedIn ? "Открыть приложение" : "Войти";
  return <div className="lp" id="top" onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
    <header className="lp-header">
      <div className="lp-wrap">
        <a className="lp-brand" href="#top" onClick={() => setOpen(false)}><Logo /><span>Дежурный <b>SRE-агент</b></span></a>
        <nav id="lp-nav" aria-label="Разделы страницы" data-open={open} onClick={() => setOpen(false)}>
          <a href="#demo">Демо</a><a href="#workflow">Как работает</a>
          <a href="#features">Возможности</a><a href="#start">Быстрый старт</a>
        </nav>
        <button className="lp-theme" aria-label={dark ? "Включить светлую тему" : "Включить тёмную тему"} onClick={toggleTheme}>
          <Icon name={dark ? "sun" : "moon"} />
        </button>
        <a className="lp-enter" href={target} aria-label={label}>
          {signedIn ? <span>Открыть<span className="lp-long"> приложение</span></span> : label}
          <ArrowUpRight size={17} />
        </a>
        <button className="lp-menu" aria-label="Меню" aria-controls="lp-nav" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? <XClose /> : <Menu01 />}
        </button>
      </div>
    </header>
    <main>
      <div className="lp-hero"><div className="lp-wrap"><IncidentDemo /></div></div>
      <Workflow />
      <section id="features" className="lp-section lp-wrap">
        <div className="lp-kicker">Возможности</div>
        <h2>Помощник системного администратора</h2>
        <p className="lp-lead">В небольшой команде дежурство часто ложится на одного человека. Агент берёт на себя сбор фактов и первую проверку версий.</p>
        <table>
          <thead><tr><th>Вручную</th><th><Logo />С агентом</th></tr></thead>
          <tbody>{comparison.map(([before, after]) => <tr key={before}>
            <td>{before}</td><td><span><Check size={18} />{after}</span></td>
          </tr>)}</tbody>
        </table>
        <div className="lp-faq">
          {details.map(([q, a]) => <details key={q}>
            <summary>{q}<ChevronDown size={20} /></summary><p>{a}</p>
          </details>)}
        </div>
      </section>
      <section id="start" className="lp-section lp-wrap">
        <div className="lp-kicker">Быстрый старт</div>
        <h2>Первое расследование</h2>
        <ol>{start.map(([title, text]) => <li key={title}><h3>{title}</h3><p>{text}</p></li>)}</ol>
        <div className="lp-actions">
          <a className="lp-cta" href={target}>{signedIn ? label : "Войти в приложение"}<ArrowRight size={18} /></a>
          <a href="#demo">Демо без входа</a>
        </div>
      </section>
    </main>
    <footer className="lp-wrap"><a className="lp-brand" href="#top"><Logo />Дежурный SRE-агент</a><a href="#top">Наверх ↑</a></footer>
  </div>;
}
