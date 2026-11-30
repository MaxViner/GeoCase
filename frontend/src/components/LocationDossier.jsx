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


export default function LocationDossier({ job }) {
    const stage = job?.stages?.location_evidence;
    const dossier = stage?.result?.dossier;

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

                                {Array.isArray(item.missing)
                                    && item.missing.length > 0 && (
                                    <p className="dossier-hypothesis-line">
                                        <span>Не хватает:</span>{" "}
                                        {item.missing.join(", ")}
                                    </p>
                                )}

                                {item.next_check && (
                                    <p className="dossier-hypothesis-check">
                                        <span>Проверка:</span>{" "}
                                        {item.next_check}
                                    </p>
                                )}
                            </article>
                        );
                    })}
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

                    <ProfileLine label="Дата файла">
                        {profile.created_at}
                    </ProfileLine>

                    <ProfileLine label="Сезон">
                        {profile.season}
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
                        && !profile.created_at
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
