import { useCallback, useEffect, useRef, useState } from "react";

import Button from "../ui/Button.jsx";
import {
    askKodaFlow,
    fetchKodaFlowStatus,
    fetchLastKodaFlow,
} from "../../api/kodaFlow.js";
import "./KodaFlowPanel.css";


/**
 * Кнопка «Спросить поток» + список гипотез от потока Koda Desktop.
 *
 * Поток отвечает долго (минуты), поэтому панель держит busy-состояние
 * с таймером и показывает последний ответ после перезагрузки страницы.
 * Ответ с applied=true сразу обновляет карту через onApplied.
 */
export default function KodaFlowPanel({ jobId, onApplied }) {
    const [status, setStatus] = useState(null);
    const [result, setResult] = useState(null);
    const [busy, setBusy] = useState(false);
    const [elapsed, setElapsed] = useState(0);
    const [error, setError] = useState("");
    const [replace, setReplace] = useState(false);
    const timerRef = useRef(null);

    const configured = Boolean(status?.configured);

    // Настройки интеграции + последний ответ при смене задания.
    useEffect(() => {
        let active = true;

        setStatus(null);
        setResult(null);
        setError("");

        fetchKodaFlowStatus(jobId, AbortSignal.timeout(10000))
            .then((data) => {
                if (active) {
                    setStatus(data);
                }
            })
            .catch((requestError) => {
                if (active) {
                    // Backend недоступен или собран без koda-flow —
                    // панель остаётся неактивной, но не «висит».
                    setStatus({
                        configured: false,
                        message: requestError?.name === "TimeoutError"
                            ? "Backend не ответил за 10 с — проверка настроек потока не выполнена."
                            : requestError?.message
                            || "Backend недоступен: настройки потока не получены.",
                    });
                }
            });

        fetchLastKodaFlow(jobId)
            .then((data) => {
                if (active) {
                    setResult({ ...data, cached: true });
                }
            })
            .catch(() => {
                // 404 — поток ещё не вызывался.
            });

        return () => {
            active = false;
        };
    }, [jobId]);

    // Таймер ожидания: поток может думать минуты.
    useEffect(() => {
        if (!busy) {
            setElapsed(0);

            return undefined;
        }

        const started = Date.now();
        timerRef.current = setInterval(
            () => setElapsed(Math.round((Date.now() - started) / 1000)),
            1000,
        );

        return () => clearInterval(timerRef.current);
    }, [busy]);

    const ask = useCallback(async () => {
        setBusy(true);
        setError("");

        try {
            const data = await askKodaFlow(jobId, {
                replace_overrides: replace,
            });

            setResult(data);

            if (data.applied && data.map_search && onApplied) {
                onApplied({
                    status: "completed",
                    result: data.map_search,
                    overrides: data.overrides || {},
                });
            }
        } catch (requestError) {
            setError(requestError?.message || "Поток не ответил.");
        } finally {
            setBusy(false);
        }
    }, [jobId, onApplied, replace]);

    const hypotheses = result?.hypotheses || [];
    const applied = Boolean(result?.applied);
    const cached = Boolean(result?.cached);

    return (
        <section className="koda-flow">
            <header className="koda-flow__head">
                <h3>Поток Koda <span className="koda-flow__beta">β</span></h3>
                <div className="koda-flow__actions">
                    {configured ? (
                        <label className="koda-flow__replace">
                            <input
                                type="checkbox"
                                checked={replace}
                                onChange={(event) => setReplace(event.target.checked)}
                            />
                            заменить правки формы
                        </label>
                    ) : null}
                    <Button
                        variant="primary"
                        disabled={!configured || busy}
                        onClick={ask}
                        title={
                            configured
                                ? "Кадры и описание уйдут в поток Koda Desktop; гипотезы применятся к карте"
                                : "Поток не настроен: добавьте KODA_FLOW_WEBHOOK_URL в backend/.env (см. KODA_FLOW.md)"
                        }
                    >
                        {busy
                            ? `Поток думает… ${formatElapsed(elapsed)}`
                            : "Спросить поток"}
                    </Button>
                </div>
            </header>

            {!status ? (
                <p className="koda-flow__hint">Проверяю настройки потока…</p>
            ) : null}

            {status && !configured ? (
                <p className="koda-flow__hint">
                    {status.message?.split("\n")[0]
                        || "Поток Koda Desktop не настроен — см. KODA_FLOW.md."}
                </p>
            ) : null}

            {busy ? (
                <p className="koda-flow__hint">
                    Ждём ответ webhook-потока: агент анализирует кадры.
                    {status?.timeout
                        ? ` Ожидание до ${Math.round(status.timeout / 60)} мин.`
                        : ""}
                </p>
            ) : null}

            {error ? <p className="koda-flow__error">{error}</p> : null}

            {result && !busy ? (
                <>
                    {result.summary ? (
                        <p className="koda-flow__summary">{result.summary}</p>
                    ) : null}

                    {cached ? (
                        <p className="koda-flow__hint">
                            Последний ответ потока
                            {result.last_run_id
                                ? ` (запуск ${result.last_run_id.slice(0, 8)}…)`
                                : ""}
                            .
                        </p>
                    ) : null}

                    {applied ? (
                        <p className="koda-flow__ok">
                            Правки применены, карта пересчитана.
                        </p>
                    ) : null}

                    {hypotheses.length ? (
                        <ul className="koda-flow__list">
                            {hypotheses.map((item) => (
                                <li
                                    key={item.id || item.label}
                                    className="koda-flow__item"
                                >
                                    <div className="koda-flow__item-head">
                                        <strong>{item.label}</strong>
                                        <span
                                            className={`koda-flow__conf koda-flow__conf--${confidenceTone(item.confidence)}`}
                                        >
                                            {Math.round((item.confidence || 0) * 100)}%
                                        </span>
                                        {item.group ? (
                                            <span className="koda-flow__tag">
                                                {item.group}
                                            </span>
                                        ) : null}
                                    </div>
                                    {item.reason ? (
                                        <p className="koda-flow__reason">
                                            {item.reason}
                                        </p>
                                    ) : null}
                                    {item.lat != null && item.lon != null ? (
                                        <p className="koda-flow__coords">
                                            {item.lat.toFixed(4)}, {item.lon.toFixed(4)}
                                            {" · r≈"}
                                            {item.radius_km ?? "?"} км
                                        </p>
                                    ) : (
                                        <p className="koda-flow__coords">
                                            без координат → строка поиска
                                        </p>
                                    )}
                                    {item.next_check ? (
                                        <p className="koda-flow__check">
                                            Проверить: {item.next_check}
                                        </p>
                                    ) : null}
                                </li>
                            ))}
                        </ul>
                    ) : (
                        <p className="koda-flow__hint">
                            Гипотез нет — журнал запуска потока на вкладке
                            «Запуски» в Koda Desktop.
                        </p>
                    )}

                    {result.notes?.length ? (
                        <ul className="koda-flow__notes">
                            {result.notes.map((note) => (
                                <li key={note}>{note}</li>
                            ))}
                        </ul>
                    ) : null}

                    {result.conflicts?.length ? (
                        <details className="koda-flow__details">
                            <summary>Расхождения ({result.conflicts.length})</summary>
                            <ul>
                                {result.conflicts.map((line) => (
                                    <li key={line}>{line}</li>
                                ))}
                            </ul>
                        </details>
                    ) : null}

                    {result.search_queries?.length ? (
                        <div className="koda-flow__queries">
                            {result.search_queries.map((query) => (
                                <a
                                    key={query}
                                    href={`https://yandex.ru/maps/?text=${encodeURIComponent(query)}`}
                                    target="_blank"
                                    rel="noreferrer"
                                >
                                    {query}
                                </a>
                            ))}
                        </div>
                    ) : null}
                </>
            ) : null}
        </section>
    );
}


function confidenceTone(value) {
    if (value >= 0.75) {
        return "high";
    }

    if (value >= 0.45) {
        return "mid";
    }

    return "low";
}


function formatElapsed(seconds) {
    const safe = Math.max(0, Math.floor(seconds || 0));

    return `${Math.floor(safe / 60)}:${String(safe % 60).padStart(2, "0")}`;
}
