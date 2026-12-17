import { useEffect, useRef, useState } from "react";
import { Activity, AlertTriangle, ArrowRight, Check, ChevronDown, ChevronLeft, ChevronRight, PauseCircle, PlayCircle, RefreshCw01, SearchLg, ShieldTick } from "@untitledui/icons";
import { Chart } from "../design/stageshow/chart";
import { useReducedMotion } from "../design/stageshow/reduced-motion";

// Самостоятельный учебный пример. Здесь нет клиента API, заявок и реальных данных.
const cases = [
  {
    label: "Память", title: "API постоянно перезапускается", metric: "Память", value: "512 / 512 МБ",
    evidence: "Контейнер api · ExitCode=137 · OOMKilled=true",
    explanation: "Код 137 говорит о принудительной остановке. Именно отметка OOMKilled подтверждает, что памяти не хватило. Причину её роста ещё предстоит выяснить.",
    data: [17,20,19,21,24,20,22,24,23,26,28,25,30,27,32,36,33,40,52,43,46,48,54,51,61,57,65,68,73,71,82,88,100,14,24,39,58,79,100],
    steps: [
      "Сервис занял все 512 МБ и перезапустился. Через две минуты расход памяти снова достиг лимита.",
      "Следователь нашёл код выхода 137. Так бывает и при ручной остановке. Проверим, кто завершил процесс.",
      "В данных контейнера есть OOMKilled = true. Система остановила процесс из-за нехватки памяти.",
      "Сервису не хватает памяти. Сравните расход до и после обновления. Перезапуск поможет лишь на время.",
    ],
  },
  {
    label: "Зависание", title: "Очередь задач растёт", metric: "В очереди", value: "84 задачи",
    evidence: "Журнал worker · deadlock detected · healthcheck timeout",
    explanation: "Обработчик сообщил о взаимной блокировке и перестал отвечать на проверочные запросы. После перезапуска стоит убедиться, что очередь сокращается.",
    data: [9,8,14,8,9,10,5,7,5,9,4,8,11,7,9,5,8,5,9,7,10,13,16,19,25,30,35,38,38,44,52,55,61,63,69,72,76,80,84],
    steps: [
      "Задачи поступают, но обработчик перестал выдавать результаты. Администратор просит разобраться в чате.",
      "Следователь нашёл в журнале сообщение о взаимной блокировке. Два процесса ждут друг друга.",
      "Проверка состояния тоже не проходит. Процесс запущен, но не отвечает. Сначала сохраним данные для разбора.",
      "Диагностика сохранена. Разрешить перезапуск обработчика в демо?",
    ],
    approval: true,
  },
  {
    label: "Мало данных", title: "Вчера прерывались запросы", metric: "Ошибки сейчас", value: "0 за 15 мин",
    evidence: "Журнал API · за вчера нет записей",
    explanation: "График охватывает только последние 15 минут. Ноль ошибок за это время ничего не говорит о доступности сервиса вчера.",
    data: Array<number>(39).fill(0),
    steps: [
      "Пользователь сообщает о вчерашнем сбое. Сейчас сервис отвечает, за последние 15 минут ошибок нет.",
      "Следователь запросил логи за вчера. В журнале нет записей за этот период.",
      "Текущее состояние не объясняет вчерашний сбой. У проверяющего нет оснований выбрать причину.",
      "Данных недостаточно. Уточните время сбоя и приложите логи за этот интервал. Изменения не предлагаются.",
    ],
  },
];

const phases = [
  { title: "Сигнал", icon: Activity }, { title: "Следователь", icon: SearchLg },
  { title: "Проверяющий", icon: ShieldTick }, { title: "Решение", icon: Check },
];

function Plot({ data }: { data: number[] }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);
  return <div ref={box} className="lp-plot" aria-hidden="true">
    {width > 0 && <Chart data={data} width={width} max={100} height={96} />}
  </div>;
}

export default function IncidentDemo() {
  const [index, setIndex] = useState(0);
  const [run, setRun] = useState(0);
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(() => !window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [visible, setVisible] = useState(false);
  const [decision, setDecision] = useState("");
  const ref = useRef<HTMLElement>(null);
  const reduced = useReducedMotion();
  const current = cases[index];
  const last = step === phases.length - 1;
  const PhaseIcon = phases[step].icon;

  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.intersectionRatio >= 0.35), { threshold: 0.35 });
    observer.observe(ref.current!);
    return () => observer.disconnect();
  }, []);
  useEffect(() => { if (reduced) setPlaying(false); }, [reduced]);
  useEffect(() => {
    if (!playing || !visible || last) return;
    let timer: number | undefined;
    const schedule = () => {
      window.clearTimeout(timer);
      if (!document.hidden) timer = window.setTimeout(() => setStep(step + 1), 5200);
    };
    schedule();
    document.addEventListener("visibilitychange", schedule);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", schedule);
    };
  }, [playing, visible, step, last, run]);

  function go(to: number, play = false) {
    if (to === 0) setRun(n => n + 1);
    setDecision("");
    setStep(to);
    setPlaying(play);
  }
  function replay() {
    go(0, !reduced);
    ref.current?.focus({ preventScroll: true });
    ref.current?.scrollIntoView({ block: "center", behavior: reduced ? "instant" : "smooth" });
  }
  const action = last ? "Сначала" : playing ? "Пауза" : "Продолжить";
  const Control = last ? RefreshCw01 : playing ? PauseCircle : PlayCircle;

  return <>
    <div className="lp-intro">
      <h1>Ваш сервис упал.<br />Агент уже<br /><em>разбирается.</em></h1>
      <p>Дежурный SRE-агент следит за сервисами, ищет причину сбоя в логах и предлагает план действий. Вы решаете, что делать дальше.</p>
      <div className="lp-actions">
        <button className="lp-cta" onClick={replay}><PlayCircle size={21} />Смотреть демо</button>
        <a href="#workflow">Как это работает <ArrowRight size={17} /></a>
      </div>
    </div>
    <section className="lp-demo" id="demo" aria-label="Демонстрация расследования" tabIndex={-1} ref={ref}>
      <div className="lp-bar">
        <span><i />Демо инцидента</span>
        <button onClick={() => last ? go(0, !reduced) : setPlaying(!playing)}><Control size={17} />{action}</button>
      </div>
      <div className="lp-screen">
        <div className="lp-cases" role="group" aria-label="Выберите сценарий">
          {cases.map((c, i) => <button key={c.label} aria-pressed={i === index}
            onClick={() => { setIndex(i); go(0, !reduced); }}>{c.label}</button>)}
        </div>
        <h2><AlertTriangle size={21} />{current.title}</h2>
        <div className="lp-metric">{current.metric}<b>{current.value}</b></div>
        <Plot key={run} data={current.data} />
        <div className="lp-axis"><span>−15 мин</span><span>−10 мин</span><span>−5 мин</span><span>Сейчас</span></div>
        <div className="lp-steps" role="group" aria-label="Этапы расследования">
          {phases.map((p, i) => <button key={p.title} aria-label={p.title} title={p.title}
            aria-current={step === i ? "step" : undefined} data-done={i <= step}
            onClick={() => go(i)} />)}
        </div>
        <div className="lp-stage-head">
          <PhaseIcon size={18} /><b>{phases[step].title}</b><span>{step + 1} / 4</span>
          <button aria-label="Предыдущий этап" disabled={!step} onClick={() => go(step - 1)}><ChevronLeft size={17} /></button>
          <button aria-label="Следующий этап" disabled={last} onClick={() => go(step + 1)}><ChevronRight size={17} /></button>
        </div>
        <div aria-live={playing && !last ? "off" : "polite"} className="lp-narration">
          <p key={index + "-" + step + decision}>{decision || current.steps[step]}</p>
          {last && current.approval && !decision && <div className="lp-decide">
            <button onClick={() => setDecision("Перезапуск подтверждён в демо. Обработчик снова принимает задачи. Реальные сервисы не затронуты.")}>Подтвердить</button>
            <button onClick={() => setDecision("Заявка отклонена. Обработчик не перезапускался. Диагностика доступна для ручного разбора.")}>Отклонить</button>
          </div>}
        </div>
        <details key={run} className="lp-evidence" onToggle={e => { if (e.currentTarget.open) setPlaying(false); }}>
          <summary>Данные проверки <ChevronDown size={16} /></summary>
          <code>{current.evidence}</code>
          <p>{current.explanation}</p>
        </details>
      </div>
    </section>
  </>;
}
