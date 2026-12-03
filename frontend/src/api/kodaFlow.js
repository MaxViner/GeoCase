import { request } from "./client.js";


/**
 * Поток Koda Desktop (Flows β): статус, вопрос, последний ответ.
 *
 * Вызов потока долгий (агент + geo-проверки, до KODA_FLOW_TIMEOUT
 * секунд) — таймаута на fetch нет, кнопка в UI держит busy-состояние.
 */

export const fetchKodaFlowStatus = (id, signal) =>
    request(`/jobs/${id}/koda-flow/status`, { signal });

export const askKodaFlow = (id, body = {}) =>
    request(`/jobs/${id}/koda-flow`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });

export const fetchLastKodaFlow = (id) =>
    request(`/jobs/${id}/koda-flow/last`);
