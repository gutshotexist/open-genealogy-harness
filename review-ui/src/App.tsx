import { useEffect, useMemo, useState } from "react";
import { api, authStore } from "./api";
import {
  BellIcon,
  CalendarIcon,
  CheckIcon,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CloseIcon,
  CompareIcon,
  FileIcon,
  FolderIcon,
  HandIcon,
  HomeIcon,
  MenuIcon,
  PlusIcon,
  SaveIcon,
  SearchIcon,
  SettingsIcon,
  ShieldIcon,
  SortIcon,
  StarIcon,
  UsersIcon,
  ZoomIn,
  ZoomOut,
} from "./icons";
import type { Organization, ResearchCase, User } from "./types";

const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === "true";

const demoCases: ResearchCase[] = [
  { id: "orlov", organization_id: "demo", code: "D-2026-0024", title: "Род Орловых", client_name: "Сергей Орлов", goal: "Проследить отцовскую линию в Тверской губернии", status: "active", stage: "acquire", next_action: "Получить ответ из ГАТО по метрическим книгам", due_date: "2026-08-17", created_at: "2026-07-12T10:00:00Z", updated_at: "2026-08-12T11:00:00Z", coverage: 56 },
  { id: "kovalev", organization_id: "demo", code: "D-2026-0025", title: "Семья Ковалёвых", client_name: "Игорь Ковалёв", goal: "Установить место брака прадеда и происхождение семьи", status: "needs_input", stage: "intake", next_action: "Уточнить у клиента место и примерный год брака", due_date: "2026-08-26", created_at: "2026-07-18T10:00:00Z", updated_at: "2026-08-12T09:00:00Z", coverage: 38 },
  { id: "berezin", organization_id: "demo", code: "D-2026-0026", title: "Линия Березиных", client_name: "Елена Березина", goal: "Подтвердить переход семьи между двумя приходами", status: "active", stage: "acquire", next_action: "Сопоставить ревизские сказки 1834 и 1858 годов", due_date: "2026-09-08", created_at: "2026-07-22T10:00:00Z", updated_at: "2026-08-11T15:00:00Z", coverage: 71 },
  { id: "antonov", organization_id: "demo", code: "D-2026-0027", title: "Род Антоновых", client_name: "Павел Антонов", goal: "Проверить родство двух однофамильных дворов", status: "active", stage: "review", next_action: "Проверить записи в исповедных росписях", due_date: "2026-08-23", created_at: "2026-07-28T10:00:00Z", updated_at: "2026-08-10T14:00:00Z", coverage: 64 },
  { id: "zhuravlev", organization_id: "demo", code: "D-2026-0028", title: "Семья Журавлёвых", client_name: "Ольга Журавлёва", goal: "Собрать документальную линию до 1780 года", status: "active", stage: "evidence", next_action: "Подготовить черновик доказательного отчёта", due_date: "2026-09-03", created_at: "2026-08-01T10:00:00Z", updated_at: "2026-08-09T13:00:00Z", coverage: 84 },
  { id: "romanov", organization_id: "demo", code: "D-2026-0029", title: "Ветка Романовых", client_name: "Наталья Романова", goal: "Найти запись о переселении семьи на Урал", status: "active", stage: "plan", next_action: "Согласовать маршрут по переселенческим фондам", due_date: "2026-09-18", created_at: "2026-08-03T10:00:00Z", updated_at: "2026-08-08T16:00:00Z", coverage: 22 },
  { id: "ustinov", organization_id: "demo", code: "D-2026-0030", title: "Род Устиновых", client_name: "Андрей Устинов", goal: "Проверить купеческое происхождение семейной ветви", status: "complete", stage: "complete", next_action: "Передать клиенту итоговый отчёт", due_date: "2026-08-14", created_at: "2026-06-20T10:00:00Z", updated_at: "2026-08-12T08:00:00Z", coverage: 100 },
];

const peopleByCase: Record<string, { surname: string; names: string[] }> = {
  orlov: { surname: "Орлов", names: ["Николай", "Анна", "Алексей", "Павел", "Мария"] },
  kovalev: { surname: "Ковалёв", names: ["Фёдор", "Дарья", "Михаил", "Иван", "Елена"] },
  berezin: { surname: "Березин", names: ["Степан", "Ольга", "Пётр", "Василий", "Анна"] },
  antonov: { surname: "Антонов", names: ["Егор", "Марфа", "Семён", "Андрей", "Вера"] },
  zhuravlev: { surname: "Журавлёв", names: ["Илья", "Софья", "Григорий", "Максим", "Надежда"] },
  romanov: { surname: "Романов", names: ["Кирилл", "Евдокия", "Яков", "Матвей", "Любовь"] },
  ustinov: { surname: "Устинов", names: ["Афанасий", "Ксения", "Иван", "Александр", "Татьяна"] },
};

const stageMeta: Record<string, { label: string; tone: string; step: string }> = {
  intake: { label: "Сбор сведений", tone: "waiting", step: "Этап 2 из 6" },
  normalize: { label: "Проверка данных", tone: "working", step: "Этап 2 из 6" },
  plan: { label: "План исследования", tone: "working", step: "Этап 2 из 6" },
  acquire: { label: "Архивный поиск", tone: "working", step: "Этап 3 из 6" },
  ingest: { label: "Загрузка документов", tone: "working", step: "Этап 3 из 6" },
  kraken: { label: "Распознавание", tone: "review", step: "Этап 4 из 6" },
  extract: { label: "Извлечение фактов", tone: "review", step: "Этап 4 из 6" },
  review: { label: "Проверка источника", tone: "review", step: "Этап 5 из 6" },
  evidence: { label: "Подготовка отчёта", tone: "report", step: "Этап 6 из 6" },
  needs_input: { label: "Нужен ответ", tone: "waiting", step: "Работа приостановлена" },
  source_gap: { label: "Нет доступа к источнику", tone: "waiting", step: "Требуется решение" },
  complete: { label: "Завершено", tone: "done", step: "Все этапы пройдены" },
  exhausted: { label: "Поиск исчерпан", tone: "done", step: "Маршрут завершён" },
};

type Filter = "all" | "active" | "needs_input" | "complete";
type Screen = "portfolio" | "case" | "review";

function Logo({ compact = false }: { compact?: boolean }) {
  return <div className={`brand ${compact ? "compact" : ""}`}><span className="brand-mark"><svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="18" /><path d="M20 32V14m0 5-6-6m6 11 7-7m-7 11-8-5m8-9 4-5M12 13l2 5m14-5-3 5" /></svg></span>{!compact && <strong>Родословная</strong>}</div>;
}

function initials(name: string) {
  return name.split(" ").filter(Boolean).map((part) => part[0]).join("").slice(0, 2).toUpperCase();
}

function personData(item: ResearchCase) {
  return peopleByCase[item.id] || { surname: item.title.split(" ").at(-1)?.replace(/ых$/, "") || "Семья", names: ["Алексей", "Анна", "Иван", "Мария", "Пётр"] };
}

function formatDate(value: string | null) {
  if (!value) return "Без срока";
  return new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", year: "numeric" }).format(new Date(`${value}T12:00:00`));
}

function dueNote(value: string | null) {
  if (!value) return "Срок не задан";
  const days = Math.ceil((new Date(`${value}T12:00:00`).getTime() - new Date("2026-08-12T12:00:00").getTime()) / 86_400_000);
  if (days < 0) return `просрочено на ${Math.abs(days)} дн.`;
  if (days === 0) return "сегодня";
  return `через ${days} дн.`;
}

function LoginScreen({ onAuthenticated }: { onAuthenticated: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setLoading(true); setError("");
    try {
      const result = await api.login({ email, password }); authStore.setToken(result.access_token);
      const organizations = await api.organizations(); if (organizations[0]) authStore.setOrganization(organizations[0].id); onAuthenticated();
    } catch (caught) { setError(caught instanceof Error ? caught.message : String(caught)); } finally { setLoading(false); }
  }
  return <main className="login-page"><section className="login-intro"><Logo /><h1>Исследования,<br />которые можно проверить</h1><p>Архивные документы, экспертные чтения и родственные связи хранятся отдельно для каждого семейного дела.</p></section><section className="login-form"><h2>Вход в бюро</h2><p>Используйте учётную запись вашей организации.</p><form onSubmit={submit}><label>Электронная почта<input type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} /></label><label>Пароль<input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>{error && <div className="form-error">{error}</div>}<button className="primary-button" disabled={loading}>{loading ? "Входим…" : "Войти"}<ChevronRight /></button></form></section></main>;
}

function Sidebar({ active, onPortfolio }: { active: "portfolio" | "review"; onPortfolio: () => void }) {
  const nav = [
    { label: "Обзор", icon: <HomeIcon /> },
    { label: "Исследования", icon: <FolderIcon />, key: "portfolio" },
    { label: "Проверка", icon: <CheckIcon />, key: "review" },
    { label: "Источники", icon: <FileIcon /> },
    { label: "Команда", icon: <UsersIcon /> },
    { label: "Настройки", icon: <SettingsIcon /> },
  ];
  return <aside className="sidebar"><Logo /><nav aria-label="Основная навигация">{nav.map((item) => <button className={item.key === active ? "active" : ""} onClick={item.key === "portfolio" ? onPortfolio : undefined} key={item.label}>{item.icon}<span>{item.label}</span></button>)}</nav><button className="collapse"><ChevronLeft />Свернуть</button></aside>;
}

function Topbar({ organization, user }: { organization: Organization; user: User }) {
  return <header className="topbar"><button className="menu-button" aria-label="Открыть меню"><MenuIcon /></button><div className="topbar-actions"><button><span className="building">▥</span>{organization.name}<ChevronDown /></button><button><UsersIcon />{user.full_name}<ChevronDown /></button><button className="notification" aria-label="Уведомления"><BellIcon /></button></div></header>;
}

function AppShell({ organization, user, active, onPortfolio, children }: { organization: Organization; user: User; active: "portfolio" | "review"; onPortfolio: () => void; children: React.ReactNode }) {
  return <div className="app-shell"><Sidebar active={active} onPortfolio={onPortfolio} /><div className="app-column"><Topbar organization={organization} user={user} />{children}</div></div>;
}

const assignees = ["Мария Соколова", "Дмитрий Волков", "Анна Петрова", "Мария Соколова", "Дмитрий Волков", "Анна Петрова", "Екатерина Лебедева"];

function CaseTable({ cases, onOpen }: { cases: ResearchCase[]; onOpen: (item: ResearchCase) => void }) {
  return <div className="case-table" role="table" aria-label="Список семейных дел"><div className="case-head" role="row"><span role="columnheader">Дело<SortIcon /></span><span role="columnheader">Этап<SortIcon /></span><span role="columnheader">Следующее действие<SortIcon /></span><span role="columnheader">Прогресс<SortIcon /></span><span role="columnheader">Срок<SortIcon /></span><span role="columnheader">Ответственный<SortIcon /></span><span /></div>{cases.map((item, index) => { const stage = stageMeta[item.stage] || stageMeta.plan; return <button className="case-row" role="row" onClick={() => onOpen(item)} key={item.id}><span className="favorite" aria-label="Добавить в избранное"><StarIcon /></span><span className="case-identity" role="cell"><strong>{item.title}</strong><small>Клиент: {item.client_name || "не указан"}</small><em>{item.goal}</em></span><span className="case-stage" role="cell"><strong>{stage.label}</strong><small>{stage.step}</small></span><span className="case-action" role="cell">{item.next_action || "Определить следующий шаг"}</span><span className="case-progress" role="cell"><strong>{item.coverage ?? 0}%</strong><span><i style={{ width: `${item.coverage ?? 0}%` }} /></span></span><span className="case-due" role="cell"><strong>{formatDate(item.due_date)}</strong><small className={dueNote(item.due_date).includes("просрочено") ? "overdue" : ""}>{dueNote(item.due_date)}</small></span><span className="case-owner" role="cell"><span>{initials(assignees[index] || "Анна Петрова")}</span>{assignees[index] || "Анна Петрова"}</span><span className="row-arrow"><ChevronRight /></span></button>; })}{cases.length === 0 && <div className="empty-list"><SearchIcon /><h2>Дела не найдены</h2><p>Измените запрос или выбранный фильтр.</p></div>}</div>;
}

const todayTasks = [
  { time: "09:30", title: "Запрос в ГАТО по делу «Род Орловых»", owner: "Мария Соколова" },
  { time: "14:00", title: "Созвон с клиентом по делу «Семья Ковалёвых»", owner: "Дмитрий Волков" },
  { time: "16:30", title: "Проверка записей в исповедных росписях", owner: "Мария Соколова" },
];

function WorkRail() {
  const team = [{ name: "Анна Петрова", load: 82 }, { name: "Мария Соколова", load: 76 }, { name: "Дмитрий Волков", load: 68 }, { name: "Екатерина Лебедева", load: 54 }, { name: "Алексей Морозов", load: 42 }];
  return <div className="work-rail" role="complementary" aria-label="Работа команды"><section><h2>Сегодня</h2><div className="today-list">{todayTasks.map((task) => <article key={task.time}><time>{task.time}</time><div><strong>{task.title}</strong><span>{task.owner}</span></div></article>)}</div><button className="text-button">Все задачи на сегодня<ChevronRight /></button></section><section className="team-load"><h2>Загрузка команды</h2>{team.map((member) => <div key={member.name}><span className="person-icon"><UsersIcon /></span><span><strong>{member.name}</strong><i><b style={{ width: `${member.load}%` }} /></i></span><em>{member.load}%</em></div>)}<button className="text-button">Перейти к планированию<ChevronRight /></button></section></div>;
}

function NewCaseDialog({ onClose, onCreate }: { onClose: () => void; onCreate: (value: { title: string; client: string; goal: string }) => Promise<void> }) {
  const [title, setTitle] = useState(""); const [client, setClient] = useState(""); const [goal, setGoal] = useState(""); const [saving, setSaving] = useState(false);
  return <div className="dialog-backdrop" role="presentation" onMouseDown={onClose}><form className="dialog" onMouseDown={(event) => event.stopPropagation()} onSubmit={async (event) => { event.preventDefault(); setSaving(true); await onCreate({ title, client, goal }); setSaving(false); }}><header><div><h2>Новое семейное дело</h2><p>Каждое дело хранит собственные документы, людей и доказательства.</p></div><button type="button" onClick={onClose} aria-label="Закрыть"><CloseIcon /></button></header><label>Название дела<input autoFocus required value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Например, Род Смирновых" /></label><label>Клиент<input value={client} onChange={(event) => setClient(event.target.value)} placeholder="Имя клиента" /></label><label>Цель исследования<textarea required minLength={10} value={goal} onChange={(event) => setGoal(event.target.value)} placeholder="Какой факт или семейную линию нужно доказать?" /></label><footer><button type="button" className="secondary-button" onClick={onClose}>Отмена</button><button className="primary-button" disabled={saving}>{saving ? "Создаём…" : "Создать дело"}</button></footer></form></div>;
}

function Portfolio({ cases, onOpen, onNew, organization }: { cases: ResearchCase[]; onOpen: (item: ResearchCase) => void; onNew: () => void; organization: Organization }) {
  const [query, setQuery] = useState(""); const [filter, setFilter] = useState<Filter>("all");
  const filtered = useMemo(() => cases.filter((item) => { const text = `${item.title} ${item.client_name} ${item.goal}`.toLocaleLowerCase("ru"); const statusMatch = filter === "all" || (filter === "active" ? item.status === "active" : item.status === filter); return statusMatch && text.includes(query.toLocaleLowerCase("ru")); }), [cases, filter, query]);
  return <div className="portfolio-layout"><main className="portfolio-main"><header className="page-heading"><div><h1>Исследования</h1><p>Все дела {organization.name.toLocaleLowerCase("ru")}, следующие действия и сроки</p></div><button className="primary-button" onClick={onNew}><PlusIcon />Новое дело</button></header><p className="portfolio-summary"><strong>{cases.filter((item) => item.status === "active" || item.status === "needs_input").length}</strong> в работе<span>·</span><strong>{cases.filter((item) => item.status === "needs_input").length}</strong> ждут ответа клиента<span>·</span><strong>43</strong> документа на проверке</p><div className="portfolio-tools"><label><SearchIcon /><input aria-label="Найти дело, клиента или персону" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Найти дело, клиента или персону" /></label><div className="filters" aria-label="Фильтры дел">{([{ id: "all", label: "Все" }, { id: "active", label: "В работе" }, { id: "needs_input", label: "Нужен ответ" }, { id: "complete", label: "Завершены" }] as { id: Filter; label: string }[]).map((item) => <button className={filter === item.id ? "active" : ""} onClick={() => setFilter(item.id)} key={item.id}>{item.label}</button>)}</div></div><CaseTable cases={filtered} onOpen={onOpen} /><footer className="pagination"><span>Показано {filtered.length} из {cases.length} дел</span><div><button disabled><ChevronLeft /></button><button className="active">1</button><button>2</button><button><ChevronRight /></button></div></footer></main><WorkRail /></div>;
}

function FamilyGraph({ item }: { item: ResearchCase }) {
  const people = personData(item); const years = ["1812–1878", "1816–1889", "1842–1903", "1848–1916", "1874–1941"];
  return <div className="family-graph"><svg viewBox="0 0 100 60" preserveAspectRatio="none" aria-hidden="true"><path d="M27 12H73M50 12V27M25 27H75M25 27V34M50 27V34M75 27V34M50 44V51" /></svg>{people.names.map((name, index) => { const positions = [[27, 3], [73, 3], [25, 30], [50, 30], [75, 30]]; return <button className={index === 3 ? "focus" : ""} style={{ left: `${positions[index][0]}%`, top: `${positions[index][1]}%` }} key={name}><span>{initials(`${name} ${people.surname}`)}</span><strong>{name} {people.surname}</strong><small>{years[index]}</small></button>; })}</div>;
}

function CaseWorkspace({ item, onBack, onReview }: { item: ResearchCase; onBack: () => void; onReview: () => void }) {
  const stage = stageMeta[item.stage] || stageMeta.plan;
  return <main className="case-page"><div className="breadcrumbs"><button onClick={onBack}>Исследования</button><ChevronRight /><span>{item.title}</span></div><header className="case-title"><div><h1>{item.title}</h1><p>{item.code} · Клиент: {item.client_name || "не указан"}</p></div><div><button className="secondary-button">Экспорт</button><button className="primary-button" onClick={onReview}>Открыть проверку</button></div></header><nav className="case-tabs"><button className="active">Обзор</button><button>Документы</button><button>Персоны</button><button>Утверждения</button><button>Отчёт</button></nav><section className="case-brief"><div><h2>Цель исследования</h2><p>{item.goal}</p></div><div><h2>Текущий этап</h2><span className={`status-tag ${stage.tone}`}>{stage.label}</span><p>{stage.step}</p></div><div><h2>Следующее действие</h2><p>{item.next_action}</p><button className="text-button">Открыть задачу<ChevronRight /></button></div><div><h2>Прогресс</h2><strong>{item.coverage ?? 0}%</strong><span className="progress-bar"><i style={{ width: `${item.coverage ?? 0}%` }} /></span></div></section><section className="graph-section"><header><div><h2>Документальное дерево</h2><p>Связи показываются только внутри этого дела. Выбранная связь ожидает проверки.</p></div><button className="secondary-button">Полное дерево</button></header><FamilyGraph item={item} /></section><section className="case-bottom"><div><h2>Последние документы</h2>{["Метрическая книга, 1861", "Исповедная роспись, 1859", "Ревизская сказка, 1850"].map((name, index) => <button onClick={index === 0 ? onReview : undefined} key={name}><FileIcon /><span><strong>{name}</strong><small>ГАТО · Ф. 127 · Оп. 1 · Д. {345 - index * 7}</small></span><span className={`status-tag ${index === 0 ? "review" : "done"}`}>{index === 0 ? "На проверке" : "Проверено"}</span><ChevronRight /></button>)}</div><div><h2>Журнал исследования</h2>{["Добавлен новый архивный документ", "Проверено чтение строки 22", "Обновлена гипотеза родства"].map((entry, index) => <article key={entry}><time>{12 - index} авг.</time><p>{entry}</p></article>)}</div></section></main>;
}

function CandidateGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="candidate-group"><h3>{title}</h3>{children}</section>;
}

function ReviewWorkspace({ item, onBack }: { item: ResearchCase; onBack: () => void }) {
  const { surname, names } = personData(item); const ocrLines = ["Месяца Сентября двадцатого дня тысяча восемьсот", "шестьдесят первого года в селе Никольском Ковровского", "уезда Владимирской губернии у священника Иоанна", "Алексеева родился сын Александр. Восприемники:", `Статский Советник Николай Петрович ${surname} и жена`, "его Александра Ивановна. Таинство крещения совершил", "священник Иоанн Алексеев."];
  const [zoom, setZoom] = useState(100); const [selectedLine, setSelectedLine] = useState(4); const [corrected, setCorrected] = useState(ocrLines[4]); const [confirmed, setConfirmed] = useState(false); const [saved, setSaved] = useState(true);
  return <main className="review-page"><header className="review-heading"><div><button onClick={onBack}><ChevronLeft />{item.title}</button><h1>Проверка документа</h1><p>Метрическая книга, 1861 · ГАТО · Ф. 127 · Оп. 1 · Д. 345 · Л. 12 об.</p></div><div><button className="secondary-button"><CompareIcon />Сравнить</button><button className="primary-button" onClick={() => setSaved(true)}><SaveIcon />{saved ? "Сохранено" : "Сохранить"}</button></div></header><nav className="case-tabs"><button className="active">Чтение</button><button>Сущности</button><button>Утверждения</button><span>Kraken 7.0.2 · модель проверена</span></nav><div className="review-workspace"><section className="document-pane"><header><div><h2>Оригинал</h2><p>Страница 12 из 248</p></div><div><button aria-label="Перемещение"><HandIcon /></button><button aria-label="Увеличить" onClick={() => setZoom((value) => Math.min(160, value + 10))}><ZoomIn /></button><button aria-label="Уменьшить" onClick={() => setZoom((value) => Math.max(60, value - 10))}><ZoomOut /></button></div></header><div className="document-image"><img src="/demo-archive-page.jpg" alt="Архивная страница" style={{ transform: `scale(${zoom / 100})` }} /><span>строка {18 + selectedLine}</span></div><footer>Масштаб {zoom}%<span>JPEG · 16,4 МБ</span></footer></section><section className="reading-pane"><header><div><h2>Чтение Kraken</h2><p>Средняя уверенность: 87%</p></div><span className="status-tag working">Машинная версия</span></header><div className="ocr-lines">{ocrLines.map((line, index) => <button className={selectedLine === index ? "selected" : ""} onClick={() => { setSelectedLine(index); setCorrected(line); setConfirmed(false); }} key={line}><span>{18 + index}</span><p>{line}</p></button>)}</div><div className="human-reading"><header><div><h2>Экспертное чтение</h2><p>Исправьте текст и подтвердите строку</p></div><span className={`status-tag ${confirmed ? "done" : "waiting"}`}>{confirmed ? "Подтверждено" : "Не проверено"}</span></header><div><span>{18 + selectedLine}</span><textarea aria-label="Проверенный текст" value={corrected} onChange={(event) => { setCorrected(event.target.value); setConfirmed(false); setSaved(false); }} /><button aria-label="Принять строку" onClick={() => setConfirmed(true)}><CheckIcon /></button></div></div><footer><button className="primary-button" onClick={() => { setConfirmed(true); setSaved(true); }}><CheckIcon />Подтвердить чтение</button><button className="secondary-button" disabled={!confirmed}><PlusIcon />Создать утверждение</button><p><ShieldIcon />Принятый факт требует экспертного чтения и ссылки на источник.</p></footer></section><aside className="candidate-pane"><header><h2>Кандидаты</h2><span>Из строки {18 + selectedLine}</span></header><CandidateGroup title="Люди">{[`${names[0]} Петрович ${surname}`, `${names[2]} ${surname}`].map((name, index) => <button className={index === 0 ? "selected" : ""} key={name}><span className="radio" /><span><strong>{name}</strong><small>Упоминание в текущей строке</small></span><FileIcon /></button>)}</CandidateGroup><CandidateGroup title="Дата"><button><CalendarIcon /><span><strong>20 сентября 1861</strong><small>Нормализовано из текста</small></span><FileIcon /></button></CandidateGroup><CandidateGroup title="Место"><button><span className="place-icon">⌾</span><span><strong>с. Никольское</strong><small>Ковровский уезд</small></span><FileIcon /></button></CandidateGroup><CandidateGroup title="Связь"><button className={confirmed ? "" : "locked"}><ShieldIcon /><span><strong>Крёстный отец — {names[0]} {surname}</strong><small>{confirmed ? "Готово к созданию" : "Сначала подтвердите чтение"}</small></span></button></CandidateGroup></aside></div></main>;
}

export default function App() {
  const [authenticated, setAuthenticated] = useState(DEMO_MODE || Boolean(authStore.token()));
  const [cases, setCases] = useState<ResearchCase[]>(DEMO_MODE ? demoCases : []);
  const [organization, setOrganization] = useState<Organization>({ id: "demo", name: "Бюро Север", slug: "bureau-sever", role: "owner" });
  const [user, setUser] = useState<User>({ id: "demo", email: "anna@example.com", full_name: "Анна Петрова" });
  const queryScreen = new URLSearchParams(window.location.search).get("screen");
  const [screen, setScreen] = useState<Screen>(queryScreen === "review" ? "review" : queryScreen === "case" ? "case" : "portfolio");
  const [selectedCaseId, setSelectedCaseId] = useState(demoCases[0].id);
  const [dialogOpen, setDialogOpen] = useState(false);
  const selectedCase = cases.find((item) => item.id === selectedCaseId) || cases[0];

  useEffect(() => {
    if (!authenticated || DEMO_MODE) return;
    Promise.all([api.me(), api.organizations()]).then(async ([nextUser, organizations]) => { setUser(nextUser); const selected = organizations.find((item) => item.id === authStore.organizationId()) || organizations[0]; if (!selected) throw new Error("Пользователь не состоит ни в одной организации"); authStore.setOrganization(selected.id); setOrganization(selected); const loaded = (await api.cases()).map((item, index) => ({ ...item, coverage: Math.max(5, 65 - index * 8) })); setCases(loaded); if (loaded[0]) setSelectedCaseId(loaded[0].id); }).catch(() => { authStore.clear(); setAuthenticated(false); });
  }, [authenticated]);

  async function createCase(value: { title: string; client: string; goal: string }) {
    const next: ResearchCase = DEMO_MODE ? { id: crypto.randomUUID(), organization_id: organization.id, code: `D-2026-${String(cases.length + 31).padStart(4, "0")}`, title: value.title, client_name: value.client || null, goal: value.goal, status: "active", stage: "intake", next_action: "Заполнить исходные сведения", due_date: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString(), coverage: 0 } : await api.createCase({ code: `D-${new Date().getFullYear()}-${String(cases.length + 1).padStart(4, "0")}`, title: value.title, client_name: value.client, goal: value.goal }); setCases((current) => [next, ...current]); setDialogOpen(false);
  }

  if (!authenticated) return <LoginScreen onAuthenticated={() => setAuthenticated(true)} />;
  return <AppShell organization={organization} user={user} active={screen === "review" ? "review" : "portfolio"} onPortfolio={() => setScreen("portfolio")}>
    {screen === "portfolio" && <Portfolio cases={cases} organization={organization} onNew={() => setDialogOpen(true)} onOpen={(item) => { setSelectedCaseId(item.id); setScreen("case"); }} />}
    {screen === "case" && selectedCase && <CaseWorkspace item={selectedCase} onBack={() => setScreen("portfolio")} onReview={() => setScreen("review")} />}
    {screen === "review" && selectedCase && <ReviewWorkspace item={selectedCase} onBack={() => setScreen("case")} />}
    {dialogOpen && <NewCaseDialog onClose={() => setDialogOpen(false)} onCreate={createCase} />}
  </AppShell>;
}
