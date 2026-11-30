import { request } from "./client.js";


/**
 * Карта-сервис: текущий результат, поля ввода и пересчёт.
 *
 * POST отправляет только изменённые поля — backend считает
 * переданные ключи ручными правками (model_fields_set).
 */

export const fetchMapSearch = (id, options = {}) =>
    request(`/jobs/${id}/map-search`, options);


export const fetchMapSearchInputs = (id, options = {}) =>
    request(`/jobs/${id}/map-search/inputs`, options);


export const fetchMapSearchGeoJSON = (id, options = {}) =>
    request(`/jobs/${id}/map-search.geojson`, options);


export const updateMapSearch = (id, payload) =>
    request(`/jobs/${id}/map-search`, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
    });


export const clearMapSearchOverrides = (id) =>
    request(`/jobs/${id}/map-search/overrides`, {
        method: "DELETE",
    });
