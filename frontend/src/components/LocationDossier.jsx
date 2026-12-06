import { useState } from "react";


const COUNTRY_FALLBACK = "Страна не определена";


function mapLink(latitude, longitude) {
    return (
        "https://www.openstreetmap.org/"
        + `?mlat=${latitude}&mlon=${longitude}`
        + `#map=15/${latitude}/${longitude}`
    );
}


function searchLink(query) {
    return (
        "https://www.openstreetmap.org/search?query="
        + encodeURIComponent(query)
    );
}


function formatPercent(value) {
    const number = Number(value);

    if (!Number.isFinite(number)) {
        return null;
    }

    return `${Math.round(number * 100)}%`;
}


function formatArea(value) {
    const number = Number(value);

    if (!Number.isFinite(number)) {
        return null;
    }

    if (number >= 1000) {
        return `${Math.round(number).toLocaleString("ru-RU")} км²`;
    }

    return `${number.toFixed(number < 10 ? 1 : 0)} км²`;
}


function formatDistance(value) {
    const number = Number(value);

    if (!Number.isFinite(number)) {
        return null;
    }

    return `${Math.round(number)} км`;
}


function formatWindow(window) {
    if (!Array.isArray(window) || window.length < 2) {
        return null;
    }

    return `${window[0]}…${window[1]}`;
}


function candidateLink(candidate) {
    if (candidate?.url) {
        return candidate.url;
    }

    if (Number.isFinite(Number(candidate?.lat))
        && Number.isFinite(Number(candidate?.lon))) {
        return mapLink(candidate.lat, candidate.lon);
    }

    return null;
}


function queryLink(query) {
    if (query?.links?.length) {
        return query.links[0].url;
    }

    if (Number.isFinite(Number(query?.lat))
        && Number.isFinite(Number(query?.lon))) {
        return mapLink(query.lat, query.lon);
    }

    return null;
}


function parseCoordinates(text) {
    const [lat, lon] = String(text || "")
        .split(/[,\s]+/)
        .map((value) => Number(String(value).replace(",", ".")));

    if (!Number.isFinite(lat) || !Number.isFinite(lon)) {
        return null;
    }

    if (lat < -90 || lat > 90 || lon < -180 || lon > 180) {
        return null;
    }

    return { lat, lon };
}


function ProfileLine({ label, children }) {
    if (!children) {
        return null;
    }

    return (
        <p className="dossier-line">
            <span>{label}:</span> {children}
        </p>
    );
}


export default function LocationDossier({ job, onReview }) {
    const stage = job?.stages?.location_evidence;
    const dossier = stage?.result?.dossier;
    const [reviewing, setReviewing] = useState(null);

    const submitReview = async (item, status) => {
        if (!onReview) {
            return;
        }

        const payload = { status };

        if (status === "confirmed") {
            const candidate = (item.candidates || [])[0];
            let coordinates = null;

            if (candidate && Number.isFinite(Number(candidate.lat))
                && Number.isFinite(Number(candidate.lon))) {
                coordinates = {
                    lat: Number(candidate.lat),
                    lon: Number(candidate.lon),
                };
            } else {
                coordinates = parseCoordinates(window.prompt(
                    "Подтверждённая точка. Введите широту и долготу "
                    + "через запятую:",
                    "",
                ));
            }

            if (!coordinates) {
                return;
            }

            payload.actual_lat = coordinates.lat;
            payload.actual_lon = coordinates.lon;
        }

        setReviewing(item.id);

        try {
            await onReview(item.id, payload);
        } finally {
            setReviewing(null);
        }
    };

    if (!stage) {
        return null;
    }

    if (!dossier) {
        return (
            <section className="panel">
                <h2>Локационное досье</h2>

                <p className="muted">
                    Досье ещё не сформировано. Этап
                    «Географические улики»
                    {stage.status === "failed"
                        ? " завершился ошибкой."
                        : " не завершён."}
                </p>

                {stage.note && (
                    <p className="muted">{stage.note}</p>
                )}
            </section>
        );
    }

    const coordinates = Array.isArray(dossier.coordinates)
        ? dossier.coordinates
        : [];

    const countries = Array.isArray(dossier.country_candidates)
        ? dossier.country_candidates
        : [];

    const places = Array.isArray(dossier.place_candidates)
        ? dossier.place_candidates
        : [];

    const queries = Array.isArray(dossier.search_queries)
        ? dossier.search_queries
        : [];

    const hypotheses = Array.isArray(dossier.hypotheses)
        ? dossier.hypotheses
        : [];

    const zone = dossier.zone || {};
    const zoneRejections = Array.isArray(zone.zone_rejections)
        ? zone.zone_rejections
        : [];
    const zoneArea = formatArea(zone.zone_area_km2);
    const priorZoneArea = formatArea(zone.prior_zone_area_km2);
    const zoneWindow = formatWindow(zone.zone_time_window);

    const profile = dossier.profile || {};
    const visual = profile.visual || {};
    const road = profile.road || {};
    const audio = profile.audio || {};

    const landscape = Array.isArray(visual.landscape)
        ? visual.landscape.join(", ")
        : "";

    return (
        <section className="panel dossier">
            <div className="section-row">
                <div>
                    <h2>Локационное досье</h2>

                    <p className="muted">
                        Гипотезы по уликам, уверенность и
                        следующие проверки.
                    </p>
                </div>
            </div>

            {dossier.summary && hypotheses.length === 0 && (
                <p className="dossier-summary">
                    {dossier.summary}
                </p>
            )}

            {hypotheses.length > 0 && (
                <div className="dossier-hypotheses">
                    <h3>Гипотезы и проверки</h3>

                    {hypotheses.map((item, index) => {
                        const percent = formatPercent(
                            item.confidence,
                        );

                        return (
                            <article
                                className="dossier-hypothesis"
                                key={item.id || index}
                            >
                                <div className="dossier-hypothesis-head">
                                    <span className="dossier-hypothesis-id">
                                        {item.id || `H${index + 1}`}
                                    </span>

                                    <strong>
                                        {item.statement}
                                    </strong>

                                    {percent && (
                                        <span className="dossier-confidence">
                                            {percent}
                                        </span>
                                    )}
                                </div>

                                {Array.isArray(item.support)
                                    && item.support.length > 0 && (
                                    <p className="dossier-hypothesis-line">
                                        <span>Подтверждает:</span>{" "}
                                        {item.support.join("; ")}
                                    </p>
                                )}

                                {Array.isArray(item.contradict)
                                    && item.contradict.length > 0 && (
                                    <p className="dossier-hypothesis-line">
                                        <span>Противоречит:</span>{" "}
                                        {item.contradict.join("; ")}
                                    </p>
                                )}

                                {item.zone && (
                                    <p className="dossier-hypothesis-line dossier-hypothesis-zone">
                                        <span>Зона:</span>{" "}
                                        {[
                                            item.zone.overlap != null
                                                && `перекрытие ${
                                                    Math.round(
                                                        item.zone.overlap * 100,
                                                    )
                                                }%`,
                                            formatDistance(
                                                item.zone.distance_km,
                                            ) && `до зоны ${
                                                formatDistance(
                                                    item.zone.distance_km,
                                                )
                                            }`,
                                            formatArea(
                                                item.zone.zone_area_km2,
                                            ) && `зона ${
                                                formatArea(
                                                    item.zone.zone_area_km2,
                                                )
                                            }`,
                                            item.zone.time_overlap != null
                                                && `по датам ${
                                                    Math.round(
                                                        item.zone
                                                            .time_overlap * 100,
                                                    )
                                                }%`,
                                        ]
                                            .filter(Boolean)
                                            .join(" · ")}
                                    </p>
                                )}

                                {item.next_check && (
                                    <p className="dossier-hypothesis-check">
                                        <span>Проверка:</span>{" "}
                                        {item.next_check}
                                    </p>
                                )}

                                {item.manual && (
                                    <p className="dossier-hypothesis-line">
                                        <span>Улика:</span> ручная
                                        правка (пониженный вес)
                                    </p>
                                )}

                                {item.review?.status && (
                                    <p className="dossier-hypothesis-line">
                                        <span>Отзыв:</span>{" "}
                                        {item.review.status === "confirmed"
                                            ? "подтверждена"
                                            : "опровергнута"}
                                    </p>
                                )}

                                {Array.isArray(item.candidates)
                                    && item.candidates.length > 0 && (
                                    <div className="dossier-hypothesis-line">
                                        <span>Точки-кандидаты:</span>
                                        <ul className="dossier-candidates">
                                            {item.candidates.map(
                                                (candidate, candidateIndex) => {
                                                    const href = candidateLink(candidate);
                                                    const score = formatPercent(
                                                        candidate.score,
                                                    );

                                                    return (
                                                        <li key={`${candidate.lat}-${candidate.lon}-${candidateIndex}`}>
                                                            {href ? (
                                                                <a
                                                                    href={href}
                                                                    target="_blank"
                                                                    rel="noreferrer"
                                                                >
                                                                    {Number(candidate.lat).toFixed(5)},{" "}
                                                                    {Number(candidate.lon).toFixed(5)}
                                                                </a>
                                                            ) : (
                                                                <span>
                                                                    {candidate.lat},{" "}
                                                                    {candidate.lon}
                                                                </span>
                                                            )}
                                                            {candidate.label && (
                                                                <span className="muted">
                                                                    {" "}· {candidate.label}
                                                                </span>
                                                            )}
                                                            {score && (
                                                                <span className="muted">
                                                                    {" "}· {score}
                                                                </span>
                                                            )}
                                                        </li>
                                                    );
                                                },
                                            )}
                                        </ul>
                                    </div>
                                )}

                                {Array.isArray(item.search_queries)
                                    && item.search_queries.length > 0 && (
                                    <div className="dossier-hypothesis-line">
                                        <span>Поиск на карте:</span>
                                        <ul className="dossier-candidates">
                                            {item.search_queries.map(
                                                (query, queryIndex) => {
                                                    const href = queryLink(query);

                                                    return (
                                                        <li key={`${query.text}-${queryIndex}`}>
                                                            {href ? (
                                                                <a href={href} target="_blank" rel="noreferrer">
                                                                    {query.text || "точка на карте"}
                                                                </a>
                                                            ) : (
                                                                <span>{query.text}</span>
                                                            )}
                                                        </li>
                                                    );
                                                },
                                            )}
                                        </ul>
                                    </div>
                                )}

                                {onReview && (
                                    <div className="dossier-review">
                                        <button
                                            type="button"
                                            className="button button-ghost"
                                            disabled={reviewing === item.id}
                                            onClick={() => submitReview(item, "confirmed")}
                                        >
                                            Подтвердить точку
                                        </button>
                                        <button
                                            type="button"
                                            className="button button-ghost"
                                            disabled={reviewing === item.id}
                                            onClick={() => submitReview(item, "rejected")}
                                        >
                                            Опровергнуть
                                        </button>
                                    </div>
                                )}
                            </article>
                        );
                    })}
                </div>
            )}

            {(zoneArea || zoneRejections.length > 0) && (
                <div className="dossier-zones">
                    <h3>Пересечение зон</h3>

                    <p className="dossier-line">
                        <span>
                            {zone.zone_narrowed
                                ? "Площадь пересечения:"
                                : "Площадь зоны (не сужена):"}
                        </span>{" "}
                        {zoneArea || "—"}
                        {priorZoneArea && (
                            <span className="muted">
                                {" "}(априор {priorZoneArea})
                            </span>
                        )}
                        {" · активных зон: "}
                        {zone.zone_active ?? 0}
                        {" · отбраковано: "}
                        {zone.zone_rejected ?? 0}
                        {zone.zone_narrowed
                            ? " · есть сужение"
                            : " · зона не сужена"}
                    </p>

                    {zoneWindow && (
                        <p className="dossier-line">
                            <span>Окно дат по зонам:</span> {zoneWindow}
                        </p>
                    )}

                    {zoneRejections.length > 0 && (
                        <ul className="dossier-zone-rejections">
                            {zoneRejections.map((item, index) => (
                                <li
                                    className="dossier-zone-rejection"
                                    key={`${item.kind}-${index}`}
                                >
                                    <strong>
                                        {item.message || "зона не заведена"}
                                    </strong>
                                    {Array.isArray(item.sources)
                                        && item.sources.length > 0 && (
                                        <span className="muted">
                                            {" "}
                                            ({item.sources.slice(0, 4)
                                                .join(", ")})
                                        </span>
                                    )}
                                </li>
                            ))}
                        </ul>
                    )}
                </div>
            )}

            <div className="dossier-grid">
                <article className="dossier-card">
                    <h3>GPS</h3>

                    {coordinates.length === 0 && (
                        <p className="muted">
                            GPS в файле нет — место
                            определяется по гипотезам ниже.
                        </p>
                    )}

                    {coordinates.map((item, index) => (
                        <p key={`${item.latitude}-${index}`}>
                            <a
                                className="dossier-link"
                                href={mapLink(
                                    item.latitude,
                                    item.longitude,
                                )}
                                target="_blank"
                                rel="noreferrer"
                            >
                                {Number(item.latitude).toFixed(5)},{" "}
                                {Number(item.longitude).toFixed(5)}
                            </a>

                            {item.origin && (
                                <span className="muted">
                                    {" "}
                                    · {item.origin}
                                </span>
                            )}
                        </p>
                    ))}
                </article>

                <article className="dossier-card">
                    <h3>Страны-кандидаты</h3>

                    {countries.length === 0 && (
                        <p className="muted">
                            Страна по тексту не выделена —
                            смотрите гипотезы по фрагментам.
                        </p>
                    )}

                    {countries.map((item) => {
                        const percent = formatPercent(item.score);

                        return (
                            <div
                                className="dossier-country"
                                key={item.code || item.name}
                            >
                                <div className="dossier-country-head">
                                    <span>
                                        {item.name
                                            || item.code
                                            || COUNTRY_FALLBACK}
                                    </span>

                                    {percent && (
                                        <span className="muted">
                                            {percent}
                                        </span>
                                    )}
                                </div>

                                <div className="dossier-bar">
                                    <span
                                        style={{
                                            width: percent || "0%",
                                        }}
                                    />
                                </div>

                                {Array.isArray(item.signals)
                                    && item.signals.length > 0 && (
                                    <ul className="dossier-signals">
                                        {item.signals.map(
                                            (signal) => (
                                                <li key={signal}>
                                                    {signal}
                                                </li>
                                            ),
                                        )}
                                    </ul>
                                )}
                            </div>
                        );
                    })}
                </article>

                <article className="dossier-card">
                    <h3>Места-кандидаты</h3>

                    {places.length === 0 && (
                        <p className="muted">
                            Топонимы не распознаны — проверьте
                            гипотезы и запросы к карте.
                        </p>
                    )}

                    {places.map((item) => (
                        <p key={item.text}>
                            {item.text}

                            <span className="muted">
                                {" "}
                                · упоминаний: {item.count}
                            </span>
                        </p>
                    ))}
                </article>

                <article className="dossier-card">
                    <h3>Признаки сцены</h3>

                    <ProfileLine label="Устройство">
                        {profile.device}
                    </ProfileLine>

                    <ProfileLine label="Освещённость">
                        {visual.lighting}
                    </ProfileLine>

                    <ProfileLine label="Погода">
                        {visual.weather}
                    </ProfileLine>

                    <ProfileLine label="Ландшафт">
                        {landscape}
                    </ProfileLine>

                    <ProfileLine label="Звук">
                        {audio.environment}
                    </ProfileLine>

                    <ProfileLine label="Дорога">
                        {road.road_detected
                            ? `${road.direction}, линия схода ${
                                road.vanishing_ratio ?? "—"
                            }`
                            : null}
                    </ProfileLine>

                    {!profile.device
                        && !visual.lighting
                        && !audio.environment
                        && !road.road_detected && (
                        <p className="muted">
                            Профиль сцены не собран — используйте
                            гипотезы и проверки ниже.
                        </p>
                    )}
                </article>
            </div>

            {queries.length > 0 && (
                <div className="dossier-queries">
                    <h3>Что проверить на карте</h3>

                    <div className="dossier-chips">
                        {queries.map((query) => (
                            <a
                                className="dossier-chip"
                                key={query}
                                href={searchLink(query)}
                                target="_blank"
                                rel="noreferrer"
                            >
                                {query}
                            </a>
                        ))}
                    </div>
                </div>
            )}
        </section>
    );
}
