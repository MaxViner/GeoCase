import { formatTime } from "../../../utils/formatTime.js";


function formatRange(values, suffix) {
    if (!Array.isArray(values) || values.length < 2) {
        return null;
    }

    return `${values[0]}–${values[1]}° ${suffix}`;
}


function clueMoments(clue) {
    const values = Array.isArray(clue?.timestamps) ? clue.timestamps : [];

    return values.slice(0, 6);
}


export default function SummaryPanel({ job, onSeek }) {
    const result = job?.stages?.summary?.result;

    if (!result) {
        return null;
    }

    const topics = Array.isArray(result.topics) ? result.topics : [];
    const theses = Array.isArray(result.theses) ? result.theses : [];
    const conclusions = Array.isArray(result.conclusions) ? result.conclusions : [];
    const clues = Array.isArray(result.location_clues) ? result.location_clues : [];
    const mainClues = Array.isArray(result.main_clues) ? result.main_clues : clues;
    const rejectionLines = Array.isArray(result.rejection_lines)
        ? result.rejection_lines
        : [];
    const report = result.analytical_report || null;

    const latitude = formatRange(report?.search_area?.latitude, "с.ш.");
    const longitude = formatRange(report?.search_area?.longitude, "в.д.");
    const sectors = Array.isArray(report?.search_area?.sectors)
        ? report.search_area.sectors
        : [];

    return (
        <section className="panel insight-panel">
            <div className="section-row">
                <div>
                    <h2>Конспект</h2>
                    <p className="muted">
                        Улики места, район поиска и проверяемые версии
                        по кадрам, речи и надписям.
                    </p>
                </div>
            </div>

            {result.overview && (
                <p className="insight-overview">{result.overview}</p>
            )}

            {report && (
                <div className="insight-block">
                    <h3>Аналитический отчёт поиска</h3>
                    <p className="insight-overview">{report.verdict}</p>

                    {report.visible_clues?.length > 0 && (
                        <>
                            <h4>Что видно на кадрах</h4>
                            <div className="insight-chips">
                                {report.visible_clues.map((item) => (
                                    <span className="insight-chip" key={item}>
                                        {item}
                                    </span>
                                ))}
                            </div>
                        </>
                    )}

                    {(latitude || longitude) && (
                        <>
                            <h4>Район поиска</h4>
                            <p>
                                {latitude && <>Широта: {latitude}. </>}
                                {longitude && <>Долгота: {longitude}. </>}
                                {report.search_area?.note}
                            </p>
                        </>
                    )}

                    {sectors.length > 0 && (
                        <ul className="insight-list">
                            {sectors.map((sector) => (
                                <li key={sector.id || sector.statement}>
                                    {sector.id && <strong>{sector.id}: </strong>}
                                    {sector.statement}
                                    {sector.lat && (
                                        <span className="muted">
                                            {" "}
                                            ({sector.lat[0]}–{sector.lat[1]}° с.ш.
                                            {sector.lon
                                                ? `, ${sector.lon[0]}–${sector.lon[1]}° в.д.`
                                                : ""})
                                        </span>
                                    )}
                                </li>
                            ))}
                        </ul>
                    )}

                    {report.candidate_types?.length > 0 && (
                        <>
                            <h4>Типы кандидатов</h4>
                            <ul className="insight-list">
                                {report.candidate_types.map((item) => (
                                    <li key={item}>{item}</li>
                                ))}
                            </ul>
                        </>
                    )}

                    {report.verification?.length > 0 && (
                        <>
                            <h4>Методика проверки</h4>
                            <ol className="insight-list">
                                {report.verification.map((item) => (
                                    <li key={item}>{item}</li>
                                ))}
                            </ol>
                        </>
                    )}

                    {report.helpful_data?.length > 0 && (
                        <>
                            <h4>Что поможет уточнить</h4>
                            <ul className="insight-list">
                                {report.helpful_data.map((item) => (
                                    <li key={item}>{item}</li>
                                ))}
                            </ul>
                        </>
                    )}
                </div>
            )}

            {mainClues.length > 0 && (
                <div className="insight-block">
                    <h3>Локационные улики</h3>

                    <ul className="insight-list">
                        {mainClues.slice(0, 12).map((clue) => (
                            <li key={`${clue.kind}-${clue.label}`}>
                                <strong>{clue.label_ru}</strong>
                                {clue.description && <> — {clue.description}</>}
                                {clueMoments(clue).length > 0 && (
                                    <span>
                                        {" "}
                                        {clueMoments(clue).map((moment) => (
                                            <button
                                                className="insight-time"
                                                key={moment}
                                                onClick={() => onSeek(moment)}
                                            >
                                                {formatTime(moment)}
                                            </button>
                                        ))}
                                    </span>
                                )}
                            </li>
                        ))}
                    </ul>
                </div>
            )}

            {rejectionLines.length > 0 && (
                <div className="insight-block">
                    <h3>Отбракованные утверждения</h3>
                    <p className="muted">
                        Эти объекты не подтверждены пиксельной проверкой
                        и не считаются уликами места.
                    </p>

                    <ul className="insight-list">
                        {rejectionLines.slice(0, 16).map((line, index) => (
                            <li key={`${index}-${line.slice(0, 24)}`}>
                                {line}
                            </li>
                        ))}
                    </ul>
                </div>
            )}

            {topics.length > 0 && (
                <div className="insight-chips">
                    {topics.slice(0, 12).map((item) => (
                        <span className="insight-chip" key={item.word}>
                            {item.word}
                            <small>{item.count}</small>
                        </span>
                    ))}
                </div>
            )}

            {theses.length > 0 && (
                <div className="insight-block">
                    <h3>Тезисы</h3>

                    <ul className="insight-list">
                        {theses.slice(0, 8).map((item) => (
                            <li key={`${item.start}-${item.text.slice(0, 24)}`}>
                                <button
                                    className="insight-time"
                                    onClick={() => onSeek(item.start)}
                                >
                                    {formatTime(item.start)}
                                </button>
                                {item.text}
                            </li>
                        ))}
                    </ul>
                </div>
            )}

            {conclusions.length > 0 && (
                <div className="insight-block">
                    <h3>Выводы</h3>

                    <ul className="insight-list">
                        {conclusions.map((item) => (
                            <li key={`${item.start}-${item.text.slice(0, 24)}`}>
                                <button
                                    className="insight-time"
                                    onClick={() => onSeek(item.start)}
                                >
                                    {formatTime(item.start)}
                                </button>
                                {item.text}
                            </li>
                        ))}
                    </ul>
                </div>
            )}
        </section>
    );
}
