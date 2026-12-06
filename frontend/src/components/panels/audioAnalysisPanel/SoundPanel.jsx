import { useMemo, useState } from "react";
import { formatTime } from "../../../utils/formatTime.js";

const SOUND_ICONS = {
    Train: "🚆",
    "Railway train": "🚆",
    "Subway, metro": "🚇",
    "Subway, metro, underground": "🚇",
    Car: "🚗",
    Truck: "🚚",
    Motorcycle: "🏍️",
    Bus: "🚌",
    Aircraft: "✈️",
    Helicopter: "🚁",
    Ship: "🚢",
    "Boat, Water vehicle": "⛵",
    "Sailboat, sailing ship": "⛵",
    "Motorboat, speedboat": "🚤",
    Siren: "🚨",
    "Police car (siren)": "🚔",
    "Ambulance (siren)": "🚑",
    "Fire engine, fire truck (siren)": "🚒",
    "Emergency vehicle": "🚨",
    "Civil defense siren": "🚨",
    "Church bell": "🔔",
    Bell: "🔔",
    "Bicycle bell": "🔔",
    "Jingle bell": "🔔",
    "Change ringing (campanology)": "🔔",
    "Wind chime": "🎐",
    Chime: "🔔",
    Rain: "🌧️",
    Thunder: "⛈️",
    Thunderstorm: "⛈️",
    Wind: "🌬️",
    Water: "🌊",
    Stream: "🌊",
    Ocean: "🌊",
    "Waves, surf": "🌊",
    Waterfall: "🌊",
    Bird: "🐦",
    "Bird vocalization, bird call, bird song": "🐦",
    Crow: "🐦‍⬛",
    "Pigeon, dove": "🕊️",
    Owl: "🦉",
    Dog: "🐕",
    Cat: "🐈",
    Rooster: "🐓",
    "Chicken, rooster": "🐓",
    Frog: "🐸",
    Cricket: "🦗",
    Cow: "🐄",
    "Cattle, bovinae": "🐄",
    Horse: "🐴",
    Sheep: "🐑",
    Goat: "🐐",
    Whale: "🐋",
    "Whale vocalization": "🐋",
    "Traffic noise, roadway noise": "🚦",
    "Vehicle horn, car horn, honking": "📯",
    "Train whistle": "🚂",
    "Train horn": "🚂",
    "Steam whistle": "🚂",
    Construction: "🏗️",
    Jackhammer: "🔨",
    Drill: "🔧",
    "Power tool": "🔧",
    Chainsaw: "🪚",
    "Lawn mower": "🌱",
    Crowd: "👥",
    Chatter: "🗣️",
    "Hubbub, speech noise, speech babble": "🗣️",
    Music: "🎵",
    Singing: "🎤",
    Choir: "🎤",
    Chant: "🕉️",
    Mantra: "🕉️",
    Alarm: "🚨",
    "Fire alarm": "🚨",
    Foghorn: "📯",
    Explosion: "💥",
    "Gunshot, gunfire": "💥",
    Fireworks: "🎆",
    Firecracker: "🧨",
    Silence: "🤫",
    "Outside, urban or manmade": "🏙️",
    "Outside, rural or natural": "🌾",
    "Inside, public space": "🏛️",
    "Inside, large room or hall": "🏛️",
    "Inside, small room": "🚪",
};

const IMPORTANCE_BADGE = {
    высокая: { label: "важно", className: "is-high" },
    средняя: null,
    низкая: null,
};

// Водные классы AudioSet: без визуальной воды это фон/блик, а не
// подтверждённый водоём (ТЗ 4.mp4, E7).
const WATER_SOUND_RE = /water|stream|ocean|wave|waterfall|river|lake|вод|руч|рек|озер|океан|волн|прибой/i;

function SoundCard({ item, onSeek, tone = "confirmed" }) {
    const [expanded, setExpanded] = useState(false);
    const icon = SOUND_ICONS[item.kind] || "🔊";
    const intervals = item.intervals || [];
    const importance = tone === "confirmed"
        ? IMPORTANCE_BADGE[item.importance]
        : null;

    return (
        <div className={`sound-card${tone === "rejected" ? " is-rejected" : ""}`}>
            <button
                type="button"
                className="sound-card__header"
                onClick={() => setExpanded((v) => !v)}
                aria-expanded={expanded}
            >
                <span className="sound-card__icon" aria-hidden="true">{icon}</span>
                <div className="sound-card__title">
                    <div className="sound-card__label-row">
                        <strong>{item.label_ru || item.kind}</strong>
                        {importance && (
                            <span className={`sound-card__badge sound-card__badge--${importance.className}`}>
                                {importance.label}
                            </span>
                        )}
                        {tone === "weak" && (
                            <span className="sound-card__badge sound-card__badge--weak">
                                слабая улика
                            </span>
                        )}
                    </div>
                    <span className="sound-card__meta">
                        {item.count} участк. · {item.total_seconds} с
                        {item.max_confidence != null && (
                            <span className="sound-card__conf">
                                {" "}· до {Math.round(item.max_confidence * 100)}%
                            </span>
                        )}
                        {tone === "rejected" && item.reject_reason && (
                            <span className="sound-card__reason">
                                {" "}· {item.reject_reason}
                            </span>
                        )}
                    </span>
                </div>
                <span className="sound-card__toggle" aria-hidden="true">
                    {expanded ? "▾" : "▸"}
                </span>
            </button>
            {expanded && intervals.length > 0 && (
                <div className="sound-card__intervals">
                    {intervals.map(([start, end], i) => (
                        <button
                            key={`${start}-${i}`}
                            type="button"
                            className="sound-card__time"
                            onClick={() => onSeek?.(start)}
                            title={`${formatTime(start)} — ${formatTime(end)}`}
                        >
                            {formatTime(start)}
                        </button>
                    ))}
                </div>
            )}
        </div>
    );
}

export default function SoundPanel({ job, onSeek, embedded = false }) {
    const stage = job?.stages?.audio_structure;

    const result = stage?.result || {};
    const sounds = result.sound_summary || [];
    const profile = result.profile || {};
    const stageStatus = stage?.status;

    const totalSounds = useMemo(
        () => sounds.reduce((sum, item) => sum + (item.count || 0), 0),
        [sounds],
    );

    const visual = job?.stages?.visual_analysis?.result || {};
    const hasVisualWater = (visual.unique_geo_clues || []).some(
        (item) => item.type === "water"
            || /^(water|river|lake|sea|river or stream)$/i.test(item.label || ""),
    );

    const isWaterSound = (item) => (
        WATER_SOUND_RE.test(`${item.kind || ""} ${item.label_ru || ""}`)
    );

    // Подтверждённые: accepted, но водные классы — только при
    // визуальной воде. Слабая улика: короткое, но очень уверенное
    // событие (сверчки). Остальное — «не подтверждено».
    const confirmedSounds = sounds.filter(
        (item) => item.accepted && !(isWaterSound(item) && !hasVisualWater),
    );
    const weakSounds = sounds.filter(
        (item) => !confirmedSounds.includes(item)
            && (item.max_confidence || 0) >= 0.85
            && (item.total_seconds || 0) >= 0.8,
    );
    const rejectedSounds = sounds.filter(
        (item) => !confirmedSounds.includes(item) && !weakSounds.includes(item),
    );

    if (!stage) return null;

    const className = embedded ? "audio-embedded" : "panel audio-panel";
    const Wrapper = embedded ? "div" : "section";

    if (stageStatus === "skipped") {
        return (
            <Wrapper className={className}>
                {!embedded && (
                    <div className="section-row">
                        <h2>Звуковые события</h2>
                    </div>
                )}
                <p className="muted">
                    {stage.error || "Аудиодорожки нет — звуковой анализ пропущен."}
                </p>
            </Wrapper>
        );
    }

    if (stageStatus === "running") {
        const percent = typeof stage.progress === "number"
            ? Math.round(stage.progress)
            : null;
        return (
            <Wrapper className={className}>
                {!embedded && (
                    <div className="section-row">
                        <h2>Звуковые события</h2>
                    </div>
                )}
                <p className="muted">
                    {stage.progress_message || "Обработка звука…"}
                    {percent != null && ` · ${percent}%`}
                </p>
            </Wrapper>
        );
    }

    if (stageStatus === "failed") {
        return (
            <Wrapper className={className}>
                {!embedded && (
                    <div className="section-row">
                        <h2>Звуковые события</h2>
                    </div>
                )}
                <p className="stage-error">
                    {stage.error || "Ошибка анализа звука."}
                </p>
            </Wrapper>
        );
    }

    const hasSounds = sounds.length > 0;
    const hasProfile = Boolean(profile && Object.keys(profile).length);
    const note = result.note;

    return (
        <Wrapper className={className}>
            {!embedded && (
                <div className="section-row">
                    <h2>Звуковые события</h2>
                    {totalSounds > 0 && (
                        <span className="insight-count">
                            {totalSounds} событий
                        </span>
                    )}
                </div>
            )}

            {embedded && totalSounds > 0 && (
                <p className="audio-embedded__count">
                    {totalSounds} звуковых участков
                </p>
            )}

            <p className="muted audio-panel__intro">
                Звуки распознаны по классам AudioSet. Это улики
                акустической обстановки — не подтверждённые координаты.
            </p>

            {!hasSounds && (
                <p className="muted">
                    {note || "Узнаваемых звуков (транспорт, сирены, колокола, природа, стройка) не найдено."}
                </p>
            )}

            {hasSounds && (
                <>
                    <h4 className="audio-panel__section-title">
                        Подтверждённые звуки
                    </h4>
                    {confirmedSounds.length > 0 ? (
                        <div className="sound-list">
                            {confirmedSounds.map((item) => (
                                <SoundCard
                                    key={`confirmed-${item.kind}-${item.label_ru}`}
                                    item={item}
                                    onSeek={onSeek}
                                />
                            ))}
                        </div>
                    ) : (
                        <p className="muted">
                            Подтверждённых звуков нет: слабые и водные
                            классы без визуальной воды перенесены ниже.
                        </p>
                    )}

                    {weakSounds.length > 0 && (
                        <>
                            <h4 className="audio-panel__section-title">
                                Слабая улика
                            </h4>
                            <p className="muted">
                                Короткие, но уверенные события: сезонная
                                подсказка, а не подтверждённый объект.
                            </p>
                            <div className="sound-list">
                                {weakSounds.map((item) => (
                                    <SoundCard
                                        key={`weak-${item.kind}-${item.label_ru}`}
                                        item={item}
                                        onSeek={onSeek}
                                        tone="weak"
                                    />
                                ))}
                            </div>
                        </>
                    )}

                    {rejectedSounds.length > 0 && (
                        <details className="audio-panel__rejected">
                            <summary>
                                Не подтверждено ({rejectedSounds.length})
                            </summary>
                            <p className="muted">
                                Фантомы и слабые классы: показаны с
                                причиной отбраковки, но не как факт.
                            </p>
                            <div className="sound-list">
                                {rejectedSounds.map((item) => (
                                    <SoundCard
                                        key={`rejected-${item.kind}-${item.label_ru}`}
                                        item={item}
                                        onSeek={onSeek}
                                        tone="rejected"
                                    />
                                ))}
                            </div>
                        </details>
                    )}
                </>
            )}

            {hasProfile && (
                <>
                    <h4 className="audio-panel__section-title">
                        Профиль громкости
                    </h4>
                    <div className="audio-profile">
                        <div className="audio-profile__row">
                            <span>Окружение</span>
                            <strong>{profile.environment || "—"}</strong>
                        </div>
                        <div className="audio-profile__row">
                            <span>Тишина</span>
                            <strong>
                                {Math.round((profile.silence_ratio || 0) * 100)}%
                            </strong>
                        </div>
                        <div className="audio-profile__row">
                            <span>Громкие участки</span>
                            <strong>
                                {Math.round((profile.loud_ratio || 0) * 100)}%
                            </strong>
                        </div>
                        <div className="audio-profile__row">
                            <span>Средний RMS</span>
                            <strong>{profile.mean_rms ?? "—"}</strong>
                        </div>
                        <div className="audio-profile__row">
                            <span>Спектральный центроид</span>
                            <strong>
                                {profile.mean_centroid_hz != null
                                    ? `${profile.mean_centroid_hz} Гц`
                                    : "—"}
                            </strong>
                        </div>
                    </div>
                </>
            )}
        </Wrapper>
    );
}
