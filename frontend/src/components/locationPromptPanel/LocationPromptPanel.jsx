import { useCallback, useEffect, useRef, useState } from "react";
import Button from "../ui/Button.jsx";
import { askLocationPrompt, saveLocationPrompt } from "../../api/locationPrompt.js";
import { aiStatus } from "../../api/jobs.js";
import "./LocationPromptPanel.css";


const STATUS_LABELS = {
    pending: "Этап ещё не запускался.",
    queued: "Этап в очереди.",
    running: "AI формирует поисковый промпт…",
};


const CONFIDENCE_LABELS = {
    low: "низкая",
    medium: "средняя",
    high: "высокая",
};


/**
 * Поисковый промпт и гипотезы — единая панель.
 *
 * Кнопка «Спросить AI» вызывает один эндпоинт; бэкенд сам решает,
 * кто отвечает (обычный провайдер или локальный Koda Desktop).
 * Разницы в реализации фронтенд не видит: формат ответа один.
 *
 * Промпт можно отредактировать вручную — кнопка «Редактировать»
 * переключает в textarea, «Сохранить» отправляет на сервер.
 */
export default function LocationPromptPanel({ job, onRetry, onRefresh }) {
    const [busy, setBusy] = useState(false);
    const [elapsed, setElapsed] = useState(0);
    const [error, setError] = useState("");
    const [provider, setProvider] = useState("");
    const [answer, setAnswer] = useState(null);
    const [editing, setEditing] = useState(false);
    const [editText, setEditText] = useState("");
    const [saving, setSaving] = useState(false);
    const [savedPrompt, setSavedPrompt] = useState(null);
    const timerRef = useRef(null);
    const textareaRef = useRef(null);

    const stage = job?.stages?.location_prompt;
    const stageResult = stage?.result || {};

    const stagePrompt = typeof stageResult.prompt === "string"
        ? stageResult.prompt.trim()
        : "";

    const stageHypotheses = Array.isArray(stageResult.hypotheses)
        ? stageResult.hypotheses
        : [];

    // Гипотезы из последнего ответа: ответ вызова → Koda-поток → этап.
    const kodaState = job?.koda_flow || {};
    const kodaHypotheses = Array.isArray(kodaState.hypotheses)
        ? kodaState.hypotheses
        : [];

    const prompt = savedPrompt ?? answer?.prompt ?? stagePrompt;
    const isEdited = stageResult.edited || editing;

    const hypotheses = (answer?.hypotheses?.length
        ? answer.hypotheses
        : null)
        || (kodaHypotheses.length ? kodaHypotheses : null)
        || stageHypotheses;

    const providerLabel = answer?.provider || provider || "AI";
    const fromFlow = (answer?.mode || (kodaHypotheses.length ? "flow" : null)) === "flow";

    // Активный провайдер — для бейджа.
    useEffect(() => {
        let active = true;

        setAnswer(null);
        setError("");
        setSavedPrompt(null);

        aiStatus()
            .then((data) => {
                if (active) setProvider(data?.provider || "");
            })
            .catch(() => {
                // Backend недоступен — бейдж останется нейтральным.
            });

        return () => {
            active = false;
        };
    }, [job?.id]);

    const startEdit = useCallback(() => {
        const current = prompt || stagePrompt || "";
        setEditText(current);
        setEditing(true);
        setTimeout(() => textareaRef.current?.focus(), 50);
    }, [prompt, stagePrompt]);

    const cancelEdit = useCallback(() => {
        setEditing(false);
        setEditText("");
    }, []);

    const saveEdit = useCallback(async () => {
        setSaving(true);
        setError("");

        try {
            const data = await saveLocationPrompt(job.id, editText);
            setSavedPrompt(data.prompt);
            setEditing(false);

            if (onRefresh) {
                await onRefresh();
            }
        } catch (requestError) {
            setError(requestError?.message || "Не удалось сохранить промпт.");
        } finally {
            setSaving(false);
        }
    }, [job?.id, editText, onRefresh]);

    // Таймер ожидания: Koda-поток может думать минуты.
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
            const data = await askLocationPrompt(job.id, {});

            setAnswer(data);

            // Обновляем задание: стадия, карта и гипотезы подтянутся
            // из job.json — фронтенд не разбирает режим ответа.
            if (onRefresh) {
                await onRefresh();
            }
        } catch (requestError) {
            setError(requestError?.message || "AI не ответил.");
        } finally {
            setBusy(false);
        }
    }, [job?.id, onRefresh]);

    const statusText = busy
        ? `AI думает… ${formatElapsed(elapsed)}`
        : (answer?.mode === "provider" && answer?.status === "queued"
            ? "Этап поставлен в очередь — результат появится после обновления."
            : STATUS_LABELS[stage?.status] || "Этап ещё не завершён.");

    return (
        <section className="panel location-prompt-panel">
            <div className="section-row">
                <div>
                    <h2>Поисковый промпт (AI)</h2>
                    <p className="muted">
                        Готовое задание для агента-геолокатора: собрано
                        по всем накопленным уликам. Это не найденные
                        координаты, а формулировка поиска.
                    </p>
                </div>

                <span className="location-prompt-panel__badge">
                    {providerLabel}
                    {stageResult.model && providerLabel !== "koda"
                        ? ` · ${stageResult.model}`
                        : ""}
                </span>
            </div>

            <div className="location-prompt-panel__actions">
                <Button
                    variant="primary"
                    onClick={ask}
                    disabled={busy}
                >
                    {busy
                        ? `AI думает… ${formatElapsed(elapsed)}`
                        : "Спросить AI"}
                </Button>
            </div>

            {error ? (
                <p className="location-prompt-panel__error">{error}</p>
            ) : null}

            {prompt ? (
                <>
                    <div className="location-prompt-panel__prompt-header">
                        {isEdited && (
                            <span className="location-prompt-panel__edited-badge">
                                вручную
                            </span>
                        )}
                        {editing ? (
                            <div className="location-prompt-panel__edit-actions">
                                <Button
                                    variant="primary"
                                    onClick={saveEdit}
                                    disabled={saving}
                                >
                                    {saving ? "Сохранение…" : "Сохранить"}
                                </Button>
                                <Button onClick={cancelEdit}>Отмена</Button>
                            </div>
                        ) : (
                            <Button onClick={startEdit}>Редактировать</Button>
                        )}
                    </div>

                    {editing ? (
                        <textarea
                            ref={textareaRef}
                            className="location-prompt-panel__text location-prompt-panel__textarea"
                            value={editText}
                            onChange={(e) => setEditText(e.target.value)}
                            spellCheck={false}
                        />
                    ) : (
                        <pre className="location-prompt-panel__text">{prompt}</pre>
                    )}

                    {hypotheses.length > 0 && (
                        <div className="location-prompt-panel__hypotheses">
                            <h3>
                                Гипотезы о месте съёмки
                                {fromFlow ? " (Koda Desktop)" : ""}
                            </h3>
                            <ul>
                                {hypotheses.map((item, index) => (
                                    <li
                                        key={`${item.place || item.label}-${index}`}
                                        className="location-prompt-panel__hypothesis"
                                    >
                                        <div className="location-prompt-panel__hypothesis-head">
                                            <strong>
                                                {item.place
                                                    || item.label
                                                    || `Гипотеза ${index + 1}`}
                                            </strong>
                                            <span className="location-prompt-panel__conf">
                                                {confidenceLabel(item.confidence)}
                                            </span>
                                            {item.group ? (
                                                <span className="location-prompt-panel__conf">
                                                    {item.group}
                                                </span>
                                            ) : null}
                                        </div>

                                        {item.region ? (
                                            <p className="muted">
                                                Зона: {item.region}
                                            </p>
                                        ) : null}

                                        {item.reason ? <p>{item.reason}</p> : null}

                                        {item.lat != null && item.lon != null ? (
                                            <p className="muted">
                                                {item.lat.toFixed(4)}, {item.lon.toFixed(4)}
                                                {item.radius_km != null
                                                    ? ` · r≈${item.radius_km} км`
                                                    : ""}
                                            </p>
                                        ) : item.place == null ? (
                                            <p className="muted">
                                                без координат → строка поиска
                                            </p>
                                        ) : null}

                                        {item.next_check ? (
                                            <p className="muted">
                                                Проверить: {item.next_check}
                                            </p>
                                        ) : null}
                                    </li>
                                ))}
                            </ul>
                        </div>
                    )}

                    {answer?.summary ? (
                        <p className="location-prompt-panel__note">
                            {answer.summary}
                        </p>
                    ) : null}

                    {answer?.applied ? (
                        <p className="location-prompt-panel__note">
                            Гипотезы применены к полям ввода, карта пересчитана.
                        </p>
                    ) : null}

                    {answer?.search_queries?.length ? (
                        <div className="location-prompt-panel__queries">
                            {answer.search_queries.map((query) => (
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

                    {answer?.conflicts?.length ? (
                        <details className="location-prompt-panel__details">
                            <summary>
                                Расхождения ({answer.conflicts.length})
                            </summary>
                            <ul>
                                {answer.conflicts.map((line) => (
                                    <li key={line}>{line}</li>
                                ))}
                            </ul>
                        </details>
                    ) : null}

                    {stageResult.input && (
                        <p className="muted location-prompt-panel__note">
                            Вход: текстовых улик {stageResult.input.text_clues ?? 0},
                            реплик {stageResult.input.transcript_segments ?? 0},
                            ориентиров {stageResult.input.landmarks ?? 0},
                            эпизодов дороги {stageResult.input.road_episodes ?? 0}.
                        </p>
                    )}

                    {stageResult.note ? (
                        <p className="muted location-prompt-panel__note">
                            {stageResult.note}
                        </p>
                    ) : null}
                </>
            ) : (
                <p className="muted">{statusText}</p>
            )}

            {stage?.status === "failed" && onRetry && !busy ? (
                <Button onClick={() => onRetry("location_prompt")}>
                    Повторить этап
                </Button>
            ) : null}
        </section>
    );
}


function confidenceLabel(value) {
    if (typeof value !== "number") {
        return CONFIDENCE_LABELS[value] || value || "—";
    }

    if (value >= 0.75) return "высокая";
    if (value >= 0.45) return "средняя";

    return "низкая";
}


function formatElapsed(seconds) {
    const safe = Math.max(0, Math.floor(seconds || 0));

    return `${Math.floor(safe / 60)}:${String(safe % 60).padStart(2, "0")}`;
}
