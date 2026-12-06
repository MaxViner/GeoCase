import { request } from "./client.js";


/**
 * Единый вызов AI для поискового промпта.
 *
 * Фронтенд не знает, кто отвечает: обычный AI-провайдер или
 * локальный Koda Desktop (Flows β). Бэкенд сам выбирает режим
 * по текущему AI_API_PROVIDER и возвращает один и тот же формат:
 *
 * {
 *   mode: "flow" | "provider",
 *   provider: "koda" | "zveno" | "routerapi",
 *   status: "completed" | "queued",
 *   prompt: "...",
 *   hypotheses: [...],
 *   summary, search_queries, notes, conflicts,
 *   applied, map_search, resolution, candidates
 * }
 */
export const askLocationPrompt = (id, body = {}) =>
    request(`/jobs/${id}/location-prompt/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });

/**
 * Сохранить отредактированный промпт (PUT).
 * Возвращает { prompt, artifact, edited, note }.
 */
export const saveLocationPrompt = (id, prompt) =>
    request(`/jobs/${id}/location-prompt/prompt`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt }),
    });
