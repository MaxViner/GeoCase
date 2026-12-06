import { useEffect, useMemo, useState } from "react";
import { describeObject, fetchAiStatus } from "../../../api/jobs.js";
import { fileUrl } from "../../../utils/fileUrl.js";
import { formatTime } from "../../../utils/formatTime.js";
import AiDescription from "../../landmarksPanel/AiDescription.jsx";


const CATEGORY_ORDER = [
    "architecture",
    "transport",
    "nature",
    "street",
    "other",
];


const CATEGORY_LABELS = {
    architecture: "Архитектура и ориентиры",
    transport: "Транспорт и дороги",
    nature: "Природа",
    street: "Уличные объекты",
    other: "Другие объекты",
};


const TABS = [
    { id: "objects", label: "Объекты" },
    { id: "scenes", label: "Сцены" },
    { id: "ocr", label: "Текст" },
    { id: "detections", label: "Гео-улики" },
    { id: "segments", label: "Семантика" },
    { id: "faces", label: "Лица" },
];


const PRIORITY_LABELS = {
    high: "сильная улика",
    medium: "средняя улика",
    low: "слабая улика",
};

const OCR_PER_PAGE = 60;
const SCENES_PER_PAGE = 10;


function resultOf(job) {
    return job?.stages?.visual_analysis?.result || {};
}


function uniqueObjects(result) {
    if (Array.isArray(result.unique_objects) && result.unique_objects.length) {
        return result.unique_objects.map((item) => ({
            ...item,
            category: item.category || "other",
            timestamps: Array.isArray(item.timestamps) ? item.timestamps : [],
        }));
    }

    return [];
}


function groupsOf(objects) {
    return CATEGORY_ORDER
        .map((category) => ({
            category,
            items: objects.filter((item) => (item.category || "other") === category),
        }))
        .filter((group) => group.items.length > 0);
}


function geometryBox(size, bbox, polygon) {
    // Геометрия приходит либо в пикселях кадра, либо в долях [0..1].
    // Для долей используем viewBox 0 0 1 1 — SVG корректно растянет.
    const points = Array.isArray(polygon)
        ? polygon.filter((point) => Array.isArray(point) && point.length === 2)
        : [];
    const rectangle = Array.isArray(bbox) && bbox.length === 4
        ? bbox.map((value) => Number(value))
        : null;
    const values = [
        ...points.flat(),
        ...(rectangle || []),
    ].filter((value) => Number.isFinite(value));

    if (!values.length) {
        return null;
    }

    const normalized = values.every((value) => value >= -0.001 && value <= 1.001);
    const width = Array.isArray(size) && size.length === 2
        ? Number(size[0])
        : 0;
    const height = Array.isArray(size) && size.length === 2
        ? Number(size[1])
        : 0;
    const viewBox = normalized || !width || !height
        ? "0 0 1 1"
        : `0 0 ${width} ${height}`;
    const polygonPoints = points
        .map(([x, y]) => `${x},${y}`)
        .join(" ");
    const rect = rectangle
        ? {
            x: rectangle[0],
            y: rectangle[1],
            width: Math.max(0, rectangle[2] - rectangle[0]),
            height: Math.max(0, rectangle[3] - rectangle[1]),
        }
        : null;

    return { viewBox, polygonPoints, rect };
}


function GeometryOverlay({ size, bbox, polygon, tone }) {
    const box = geometryBox(size, bbox, polygon);

    if (!box) {
        return null;
    }

    return (
        <svg
            className={`geo-clue-overlay${tone ? ` geo-clue-overlay--${tone}` : ""}`}
            viewBox={box.viewBox}
            preserveAspectRatio="xMidYMid meet"
            aria-hidden="true"
        >
            {box.polygonPoints && (
                <polygon points={box.polygonPoints} />
            )}
            {!box.polygonPoints && box.rect && (
                <rect
                    x={box.rect.x}
                    y={box.rect.y}
                    width={box.rect.width}
                    height={box.rect.height}
                />
            )}
        </svg>
    );
}


function TimeChips({ timestamps, onSeek, limit = 8 }) {
    if (!timestamps?.length) {
        return null;
    }

    return (
        <div className="landmark-times">
            {timestamps.slice(0, limit).map((timestamp) => (
                <button
                    className="interval-chip"
                    key={timestamp}
                    onClick={() => onSeek(timestamp)}
                >
                    {formatTime(timestamp)}
                </button>
            ))}

            {timestamps.length > limit && (
                <span className="muted">+{timestamps.length - limit}</span>
            )}
        </div>
    );
}


function ObjectsTab({ job, result, onSeek }) {
    const objects = uniqueObjects(result);
    const [aiStatus, setAiStatus] = useState(null);
    const [aiState, setAiState] = useState({});

    useEffect(() => {
        let active = true;

        fetchAiStatus()
            .then((status) => {
                if (active) {
                    setAiStatus(status);
                }
            })
            .catch(() => {
                if (active) {
                    setAiStatus({ configured: false, message: "" });
                }
            });

        return () => {
            active = false;
        };
    }, []);

    useEffect(() => {
        setAiState({});
    }, [job?.id]);

    const requestDescription = async (label, refresh) => {
        setAiState((current) => ({
            ...current,
            [label]: { loading: true, error: "" },
        }));

        try {
            const payload = await describeObject(job.id, label, { refresh });

            setAiState((current) => ({
                ...current,
                [label]: {
                    loading: false,
                    error: "",
                    description: payload.description,
                },
            }));
        } catch (error) {
            setAiState((current) => ({
                ...current,
                [label]: {
                    loading: false,
                    error: error.message,
                },
            }));
        }
    };

    if (!objects.length) {
        return <p className="muted">Семантические объекты не найдены.</p>;
    }

    return (
        <div className="landmark-groups">
            {groupsOf(objects).map((group) => (
                <section className="landmark-group" key={group.category}>
                    <h3>{CATEGORY_LABELS[group.category]}</h3>

                    <div className="landmark-list">
                        {group.items.map((item) => {
                            const timestamps = item.timestamps || [];

                            return (
                                <article className="landmark-card" key={item.label}>
                                    {item.best_frame && (
                                        <button
                                            className="landmark-thumb"
                                            onClick={() => onSeek(
                                                item.best_timestamp
                                                ?? timestamps[0]
                                                ?? 0,
                                            )}
                                            title="Перейти к лучшему кадру"
                                        >
                                            <img
                                                src={fileUrl(job.id, item.best_frame)}
                                                alt={item.label_ru || item.label}
                                                loading="lazy"
                                            />

                                            <GeometryOverlay
                                                size={item.best_image_size}
                                                bbox={item.best_bbox}
                                                polygon={item.best_polygon}
                                            />
                                        </button>
                                    )}

                                    <div className="landmark-body">
                                        <div className="landmark-title">
                                            <strong>{item.label_ru || item.label}</strong>
                                            <span className="landmark-count">
                                                {item.frame_count ?? timestamps.length} кадр.
                                            </span>
                                        </div>

                                        <p className="muted">
                                            до {item.max_area_percent ?? 0}% кадра
                                            {Number.isFinite(Number(item.mean_confidence))
                                                ? ` · уверенность ${Math.round(Number(item.mean_confidence) * 100)}%`
                                                : ""}
                                        </p>

                                        <TimeChips
                                            timestamps={timestamps}
                                            onSeek={onSeek}
                                        />

                                        <AiDescription
                                            description={
                                                aiState[item.label]?.description
                                                ?? item.ai_description
                                            }
                                            loading={aiState[item.label]?.loading}
                                            error={aiState[item.label]?.error}
                                            configured={aiStatus?.configured}
                                            hint={aiStatus?.message}
                                            onRequest={(refresh) => requestDescription(
                                                item.label,
                                                refresh,
                                            )}
                                        />
                                    </div>
                                </article>
                            );
                        })}
                    </div>
                </section>
            ))}
        </div>
    );
}


function ClueThumb({ job, item, onSeek }) {
    const timestamps = Array.isArray(item.timestamps)
        ? item.timestamps
        : [];
    const size = Array.isArray(item.best_image_size)
        ? item.best_image_size
        : null;

    if (!item.best_frame) {
        return null;
    }

    return (
        <button
            className="landmark-thumb geo-clue-thumb"
            onClick={() => onSeek(
                item.best_timestamp
                ?? timestamps[0]
                ?? 0,
            )}
            title="Перейти к лучшему кадру"
        >
            <img
                src={fileUrl(job.id, item.best_frame)}
                alt={item.label_ru || item.label}
                loading="lazy"
            />

            <GeometryOverlay
                size={size}
                bbox={item.best_bbox}
                polygon={item.best_polygon}
                tone="accepted"
            />

            <span className="geo-clue-badge geo-clue-badge--accepted">
                подтверждено
            </span>
        </button>
    );
}


function GeoCluesTab({ job, result, onSeek }) {
    const items = Array.isArray(result.unique_geo_clues)
        ? result.unique_geo_clues
        : [];
    const rejections = Array.isArray(result.clue_rejections)
        ? result.clue_rejections
        : [];
    const summaries = Array.isArray(result.frame_summaries)
        ? result.frame_summaries
        : [];
    const counts = result.counts || {};
    const firstSummary = summaries[0] || null;
    const geoModels = result.geo_clue_models || {};
    const detectorState = geoModels?.detector?.state;
    const detectorError = result.detector_error
        || geoModels?.detector?.error;

    if (!items.length) {
        // «Не загружена» ≠ «недоступна»: модель грузится лениво,
        // и до первого кадра она обязана быть не загружена.
        const unavailable = detectorState === "failed_fatal"
            || detectorState === "disabled";
        const retrying = detectorState === "failed_transient"
            || detectorState === "retry_scheduled";

        return (
            <div className="insight-block">
                <p className="muted">
                    {unavailable
                        ? `Детектор гео-улик недоступен: ${
                            detectorError || "модели не установлены"
                        }.`
                        : retrying
                            ? `Детектор гео-улик пока не загружен (${
                                detectorError || "временный сбой"
                            }); повторная попытка через ${
                                geoModels?.detector
                                    ?.retry_in_seconds ?? "несколько"
                            } с.`
                            : "Гео-улики не найдены."}
                </p>

                {detectorError && !unavailable && !retrying && (
                    <p className="muted">{detectorError}</p>
                )}
            </div>
        );
    }

    return (
        <div className="landmark-groups">
            <div className="geo-clue-summary">
                <div>
                    <strong>Вывод по кадрам</strong>
                    <p className="muted">
                        {firstSummary?.summary_text
                            || "Сильные улики помогают сузить район поиска; слабые — только уточняют контекст."}
                    </p>
                </div>

                <div className="insight-chips">
                    <span className="insight-chip">
                        Сильных: {counts.strong_clues_total ?? 0}
                    </span>
                    <span className="insight-chip">
                        Кадров с уликами: {counts.frames_with_geo_clues ?? 0}
                    </span>
                    {firstSummary?.dominant_terrain_ru && (
                        <span className="insight-chip">
                            {firstSummary.dominant_terrain_ru}
                        </span>
                    )}
                </div>

                {firstSummary?.suggested_next_step && (
                    <p className="muted">
                        Следующий шаг: {firstSummary.suggested_next_step}
                    </p>
                )}
            </div>

            <div className="landmark-list">
                {items.map((item) => {
                    const timestamps = Array.isArray(item.timestamps)
                        ? item.timestamps
                        : [];
                    const priority = item.match_priority || "low";

                    return (
                        <article className="landmark-card" key={item.label}>
                            <ClueThumb
                                job={job}
                                item={item}
                                onSeek={onSeek}
                            />

                            <div className="landmark-body">
                                <div className="landmark-title">
                                    <strong>{item.label_ru || item.label}</strong>
                                    <span className="landmark-count">
                                        {item.frame_count ?? timestamps.length} кадр.
                                    </span>
                                </div>

                                <div className="geo-clue-meta">
                                    <span className={`clue-priority clue-priority-${priority}`}>
                                        {PRIORITY_LABELS[priority] || priority}
                                    </span>
                                    <span className="muted">
                                        уверенность{" "}
                                        {Math.round(Number(item.max_confidence || 0) * 100)}%
                                    </span>
                                    {item.best_visibility_fraction != null && (
                                        <span className="muted">
                                            видно{" "}
                                            {Math.round(
                                                Number(item.best_visibility_fraction) * 100
                                            )}%
                                        </span>
                                    )}
                                    {item.best_shape_complexity != null && (
                                        <span className="muted">
                                            сложность{" "}
                                            {Number(item.best_shape_complexity).toFixed(1)}
                                        </span>
                                    )}
                                </div>

                                {item.descriptions?.[0] && (
                                    <p className="muted geo-clue-description">
                                        {item.descriptions[0]}
                                    </p>
                                )}

                                <TimeChips
                                    timestamps={timestamps}
                                    onSeek={onSeek}
                                />
                            </div>
                        </article>
                    );
                })}
            </div>

            {rejections.length > 0 && (
                <details className="geo-clue-rejected">
                    <summary>
                        Отклонено гигиеной ({rejections.length})
                    </summary>
                    <p className="muted">
                        Это не улики: макро-кадры находок, детали кузова,
                        тонкие рамки и ложные маски. Причина указана,
                        чтобы отчёт не выдавал их за факт.
                    </p>
                    <ul className="geo-clue-rejected__list">
                        {rejections.slice(0, 40).map((item, index) => (
                            <li key={`${item.timestamp}-${item.label}-${index}`}>
                                <button
                                    type="button"
                                    className="interval-chip"
                                    onClick={() => onSeek(
                                        Number(item.timestamp) || 0,
                                    )}
                                >
                                    {formatTime(Number(item.timestamp) || 0)}
                                </button>
                                <span>
                                    {item.label_ru || item.label}:{" "}
                                    {item.reason || "не прошло проверку"}
                                </span>
                            </li>
                        ))}
                    </ul>
                    {rejections.length > 40 && (
                        <p className="muted">
                            Показаны первые 40 из {rejections.length}.
                        </p>
                    )}
                </details>
            )}
        </div>
    );
}


function SegmentsTab({ result }) {
    const profile = result.profile || {};
    const landscape = Array.isArray(profile.landscape)
        ? profile.landscape.join(", ")
        : "";

    return (
        <div className="insight-block">
            <h3>Визуальный профиль</h3>

            <p className="muted">
                Метод разметки: {result.method || "нет данных"}
                {result.model ? ` · ${result.model}` : ""}.
                {result.segmentation_error
                    ? ` Ошибка модели: ${result.segmentation_error}`
                    : ""}
            </p>

            <dl className="profile-grid">
                <div>
                    <dt>Освещение</dt>
                    <dd>{profile.lighting || "—"}</dd>
                </div>
                <div>
                    <dt>Погода</dt>
                    <dd>{profile.weather || "—"}</dd>
                </div>
                <div>
                    <dt>Сезон</dt>
                    <dd>{profile.season || "—"}</dd>
                </div>
                <div>
                    <dt>Ландшафт</dt>
                    <dd>{landscape || "—"}</dd>
                </div>
                <div>
                    <dt>Кадров</dt>
                    <dd>
                        {result.successful_frames ?? 0} из{" "}
                        {result.sampled_frames ?? 0}
                    </dd>
                </div>
                <div>
                    <dt>Сегментов</dt>
                    <dd>{result.segment_count ?? 0}</dd>
                </div>
            </dl>
        </div>
    );
}


function FacesTab({ job, result, onSeek }) {
    const people = Array.isArray(result.people) ? result.people : [];

    if (!people.length) {
        return (
            <p className="muted">
                {result.face_available === false
                    ? "Модель лиц недоступна."
                    : "Лица не найдены."}
            </p>
        );
    }

    return (
        <div className="faces-grid">
            {people.map((person) => {
                const best = person.best_frame || {};

                return (
                    <article className="faces-card" key={person.label}>
                        <button
                            className="faces-media"
                            onClick={() => onSeek(person.first_start)}
                            title="Перейти к первому появлению"
                        >
                            {best.artifact ? (
                                <img
                                    src={fileUrl(job.id, best.artifact)}
                                    alt={person.label || "Человек"}
                                    loading="lazy"
                                />
                            ) : (
                                <span className="faces-placeholder" />
                            )}

                            <span className="kf-frame-time">
                                {formatTime(best.timestamp ?? person.first_start)}
                            </span>
                        </button>

                        <div className="faces-body">
                            <strong>{person.label || "Человек"}</strong>
                            <span className="muted">
                                {person.frame_count || 0} кадр. · с{" "}
                                {formatTime(person.first_start)}
                            </span>

                            <TimeChips
                                timestamps={person.timestamps || []}
                                onSeek={onSeek}
                                limit={4}
                            />
                        </div>
                    </article>
                );
            })}
        </div>
    );
}


function ScenesTab({ job, onSeek }) {
    const stage = job?.stages?.scenes;
    const result = stage?.result || {};
    const intervals = Array.isArray(result.intervals) ? result.intervals : [];
    const [page, setPage] = useState(1);

    useEffect(() => {
        setPage(1);
    }, [job?.id, intervals.length]);

    if (!intervals.length) {
        return (
            <p className="muted">
                {stage?.status === "skipped"
                    ? stage.error || "Поиск сцен пропущен."
                    : "Сцены не найдены."}
            </p>
        );
    }

    const pages = Math.max(1, Math.ceil(intervals.length / SCENES_PER_PAGE));
    const current = Math.min(page, pages);
    const offset = (current - 1) * SCENES_PER_PAGE;
    const visible = intervals.slice(offset, offset + SCENES_PER_PAGE);

    return (
        <div className="insight-block">
            <p className="muted">
                Найдено сцен: {result.scene_count ?? intervals.length}.
                Нажмите на время, чтобы перейти к началу сцены.
            </p>

            <ol
                className="transcript-list"
                start={offset + 1}
            >
                {visible.map(([start, end], index) => (
                    <li
                        className="transcript-row"
                        key={`${start}-${offset + index}`}
                    >
                        <button
                            className="insight-time"
                            onClick={() => onSeek(start)}
                        >
                            {formatTime(start)}
                        </button>

                        <div className="transcript-text">
                            Сцена {offset + index + 1}
                            {" · "}
                            {formatTime(start)} — {formatTime(end)}
                            <span className="muted">
                                {" "}({Math.max(0, Math.round(end - start))} с)
                            </span>
                        </div>
                    </li>
                ))}
            </ol>

            {pages > 1 && (
                <div className="insight-pager">
                    <button
                        className="insight-page-button"
                        disabled={current <= 1}
                        onClick={() => setPage(current - 1)}
                    >
                        ←
                    </button>

                    <span className="muted">
                        {current} / {pages}
                    </span>

                    <button
                        className="insight-page-button"
                        disabled={current >= pages}
                        onClick={() => setPage(current + 1)}
                    >
                        →
                    </button>
                </div>
            )}
        </div>
    );
}


function OcrTab({ job, onSeek }) {
    const stage = job?.stages?.visual_analysis || job?.stages?.ocr;
    const [page, setPage] = useState(1);

    const items = useMemo(() => {
        if (!stage) {
            return [];
        }

        const aggregated = stage?.result?.text_observations;
        const list = Array.isArray(aggregated) && aggregated.length
            ? aggregated
            : (stage.observations || []).filter(
                (item) => item?.data?.kind === "text_observation"
                    || item?.extractor === "rapidocr"
                    || stage === job?.stages?.ocr,
            );

        return list
            .filter((item) => item && item.text)
            .slice()
            .sort((a, b) => (Number(a.start) || 0) - (Number(b.start) || 0));
    }, [stage, job?.stages?.ocr]);

    useEffect(() => {
        setPage(1);
    }, [job?.id]);

    if (!items.length) {
        const frameCount = stage?.result?.frames?.length ?? 0;

        return (
            <p className="muted">
                {stage?.status === "skipped"
                    ? stage.error || "Распознавание текста пропущено."
                    : frameCount > 0
                        ? `Проверено кадров: ${frameCount}. Читаемого текста не найдено.`
                        : "Текст на кадрах не найден."}
            </p>
        );
    }

    const pages = Math.max(1, Math.ceil(items.length / OCR_PER_PAGE));
    const current = Math.min(page, pages);
    const visible = items.slice(
        (current - 1) * OCR_PER_PAGE,
        current * OCR_PER_PAGE,
    );

    return (
        <div className="insight-block">
            <p className="muted">
                Распознано фрагментов: {items.length}.
                Нажмите на время, чтобы перейти к кадру.
            </p>

            <ol className="transcript-list">
                {visible.map((item, index) => (
                    <li
                        className="transcript-row"
                        key={item.id || `${item.start}-${index}`}
                    >
                        <button
                            className="insight-time"
                            onClick={() => onSeek(Number(item.start) || 0)}
                        >
                            {formatTime(Number(item.start) || 0)}
                        </button>

                        {item.artifact ? (
                            <button
                                className="landmark-thumb ocr-thumb"
                                onClick={() => onSeek(Number(item.start) || 0)}
                                title="Перейти к кадру"
                            >
                                <img
                                    src={fileUrl(job.id, item.artifact)}
                                    alt={item.text}
                                    loading="lazy"
                                />
                            </button>
                        ) : null}

                        <div className="transcript-text">
                            {item.text}

                            {Number.isFinite(Number(item.recognition_score)) && (
                                <span className="muted">
                                    {" "}· {Math.round(Number(item.recognition_score) * 100)}%
                                </span>
                            )}
                        </div>
                    </li>
                ))}
            </ol>

            {pages > 1 && (
                <div className="insight-pager">
                    <button
                        className="insight-page-button"
                        disabled={current <= 1}
                        onClick={() => setPage(current - 1)}
                    >
                        ←
                    </button>

                    <span className="muted">
                        {current} / {pages}
                    </span>

                    <button
                        className="insight-page-button"
                        disabled={current >= pages}
                        onClick={() => setPage(current + 1)}
                    >
                        →
                    </button>
                </div>
            )}
        </div>
    );
}


export default function VisualAnalysisPanel({ job, onSeek }) {
    const hasVisual = Boolean(job?.stages?.visual_analysis);
    const hasScenes = Boolean(job?.stages?.scenes);
    const hasOcr = Boolean(job?.stages?.ocr);

    const defaultTab = hasVisual
        ? "objects"
        : hasScenes
            ? "scenes"
            : "ocr";

    const [tab, setTab] = useState(defaultTab);

    useEffect(() => {
        setTab(defaultTab);
    }, [job?.id, defaultTab]);

    if (!hasVisual && !hasScenes && !hasOcr) {
        return null;
    }

    const result = resultOf(job);
    const counts = result.counts || {};

    const sceneCount = job?.stages?.scenes?.result?.scene_count ?? 0;
    const textCount = Array.isArray(result.text_observations)
        ? result.text_observations.length
        : (job?.stages?.ocr?.observations?.length ?? 0);
    const frameCount = counts.frames ?? result.successful_frames ?? 0;

    const summary = [];
    if (sceneCount > 0) summary.push(`${sceneCount} сцен`);
    if (textCount > 0) summary.push(`${textCount} текстов`);
    if (frameCount > 0) summary.push(`${frameCount} кадр.`);

    return (
        <section className="panel analysis-panel">
            <div className="section-row">
                <div>
                    <h2>Визуальный анализ</h2>
                    <p className="muted">
                        Сцены, текст на кадрах, семантическая разметка,
                        гео-улики Grounding DINO + SAM2 и анонимные лица.
                        Это визуальные улики, а не подтверждённые координаты.
                    </p>
                </div>

                {summary.length > 0 && (
                    <span className="insight-count">
                        {summary.join(" · ")}
                    </span>
                )}
            </div>

            <div className="analysis-tabs" role="tablist">
                {TABS.map((item) => (
                    <button
                        key={item.id}
                        type="button"
                        role="tab"
                        aria-selected={tab === item.id}
                        className={`analysis-tab ${tab === item.id ? "is-active" : ""}`}
                        onClick={() => setTab(item.id)}
                    >
                        {item.label}
                    </button>
                ))}
            </div>

            <div className="analysis-tab-body">
                {tab === "objects" && (
                    <ObjectsTab job={job} result={result} onSeek={onSeek} />
                )}

                {tab === "scenes" && (
                    <ScenesTab job={job} onSeek={onSeek} />
                )}

                {tab === "ocr" && (
                    <OcrTab job={job} onSeek={onSeek} />
                )}

                {tab === "detections" && (
                    <GeoCluesTab job={job} result={result} onSeek={onSeek} />
                )}

                {tab === "segments" && (
                    <SegmentsTab result={result} />
                )}

                {tab === "faces" && (
                    <FacesTab job={job} result={result} onSeek={onSeek} />
                )}
            </div>
        </section>
    );
}
