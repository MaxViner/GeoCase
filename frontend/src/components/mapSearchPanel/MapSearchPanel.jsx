import {
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
} from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import Button from "../ui/Button.jsx";
import KodaFlowPanel from "../kodaFlowPanel/KodaFlowPanel.jsx";
import {
    clearMapSearchOverrides,
    fetchMapSearch,
    updateMapSearch,
} from "../../api/mapSearch.js";
import { formatTime } from "../../utils/formatTime.js";
import "./MapSearchPanel.css";


const OSM_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";

// Порядок добавления слоёв = порядок отрисовки (снизу вверх).
const LAYER_ORDER = [
    "frame",
    "region",
    "band",
    "zone_intersection",
    "excluded",
    "candidate_area",
    "area",
    "candidate",
    "target",
];

const LAYER_META = {
    target: { label: "Итоговая точка", color: "#2f9e44" },
    area: { label: "Область поиска", color: "#2f9e44" },
    candidate: { label: "Точки-кандидаты", color: "#1c7ed6" },
    candidate_area: { label: "Радиусы кандидатов", color: "#1c7ed6" },
    band: { label: "Полосы широт", color: "#f08c00" },
    region: { label: "Регион", color: "#7048e8" },
    frame: { label: "Начальная рамка", color: "#868e96" },
    excluded: { label: "Исключённые области", color: "#e03131" },
    zone_intersection: { label: "Пересечение зон", color: "#0ca678" },
};

const RESOLUTION_TITLES = {
    point: "Точка съёмки",
    narrow_area: "Узкая область поиска",
    wide_area: "Область поиска",
    bands: "Априорная область",
    pending: "Привязка ещё не рассчитана",
};

const SOURCE_LABELS = {
    auto: "из видео",
    user: "ручное",
    empty: "пусто",
};

const LANDSCAPE_HINT = "water, forest, field, urban, road, wetland";


function asList(value) {
    return Array.isArray(value) ? value : [];
}


function textOf(item) {
    if (typeof item === "string") {
        return item;
    }

    if (item && typeof item === "object") {
        return String(
            item.text
            ?? item.label
            ?? item.name
            ?? item.display
            ?? item.code
            ?? "",
        );
    }

    return "";
}


function postText(item) {
    if (typeof item === "string") {
        return item;
    }

    if (!item || typeof item !== "object") {
        return "";
    }

    const ref = item.road_ref ? String(item.road_ref) : "";
    const km = item.km !== null && item.km !== undefined
        ? `${item.km} км`
        : "";

    return [ref, km].filter(Boolean).join(", ");
}


function bboxText(bbox) {
    return asList(bbox).map((value) => String(value)).join(", ");
}


function linesOf(text) {
    return String(text ?? "")
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);
}


function draftFromFields(fields) {
    const byId = new Map(asList(fields).map((item) => [item.id, item.value]));
    const band = asList(byId.get("latitude_band"));
    const dates = asList(byId.get("date_window"));
    const center = byId.get("center") || {};

    return {
        place_queries: asList(byId.get("place_queries")).map(textOf).join("\n"),
        region_query: textOf(byId.get("region_query")),
        road_posts: asList(byId.get("road_posts")).map(postText).join("\n"),
        latitude_band: {
            from: band[0] ?? "",
            to: band[1] ?? "",
        },
        date_window: {
            from: dates[0] || "",
            to: dates[1] || "",
        },
        country: textOf(byId.get("country")),
        landscape: asList(byId.get("landscape")).join(", "),
        exclude_areas: asList(byId.get("exclude_areas")).map(bboxText).join("\n"),
        center: {
            lat: center?.lat ?? "",
            lon: center?.lon ?? "",
        },
        max_radius_km: byId.get("max_radius_km") ?? "",
        use_network: byId.get("use_network") !== false,
    };
}


function numberOrNull(value) {
    if (value === "" || value === null || value === undefined) {
        return null;
    }

    const parsed = Number(String(value).replace(",", "."));

    return Number.isFinite(parsed) ? parsed : null;
}


function buildPayload(draft, dirty, originals) {
    const payload = {};

    if (dirty.has("place_queries")) {
        payload.place_queries = linesOf(draft.place_queries).map((text) => {
            const match = originals.place_queries.find(
                (item) => textOf(item) === text,
            );

            return match && typeof match === "object" ? match : text;
        });
    }

    if (dirty.has("road_posts")) {
        payload.road_posts = linesOf(draft.road_posts).map((text) => {
            const match = originals.road_posts.find(
                (item) => postText(item) === text,
            );

            return match && typeof match === "object" ? match : text;
        });
    }

    if (dirty.has("region_query")) {
        payload.region_query = String(draft.region_query || "").trim() || null;
    }

    if (dirty.has("latitude_band")) {
        const from = numberOrNull(draft.latitude_band.from);
        const to = numberOrNull(draft.latitude_band.to);

        if (from === null && to === null) {
            payload.latitude_band = null;
        } else if (from === null || to === null) {
            throw new Error("Полоса широт: укажите обе границы.");
        } else if (from >= to) {
            throw new Error("Полоса широт: нижняя граница должна быть меньше верхней.");
        } else if (from < -90 || to > 90) {
            throw new Error("Полоса широт: значения должны быть в диапазоне −90…90.");
        } else {
            payload.latitude_band = [from, to];
        }
    }

    if (dirty.has("date_window")) {
        const from = String(draft.date_window.from || "").trim();
        const to = String(draft.date_window.to || "").trim();

        payload.date_window = from && to ? [from, to] : null;
    }

    if (dirty.has("country")) {
        payload.country = String(draft.country || "").trim() || null;
    }

    if (dirty.has("landscape")) {
        payload.landscape = String(draft.landscape || "")
            .split(",")
            .map((item) => item.trim().toLowerCase())
            .filter(Boolean);
    }

    if (dirty.has("exclude_areas")) {
        payload.exclude_areas = linesOf(draft.exclude_areas).map((line) => {
            const values = line
                .split(",")
                .map((item) => numberOrNull(item.trim()));

            if (values.length !== 4 || values.some((item) => item === null)) {
                throw new Error(
                    `Исключённая область «${line}»: нужны 4 числа (запад, юг, восток, север).`,
                );
            }

            return values;
        });
    }

    if (dirty.has("center")) {
        const lat = numberOrNull(draft.center.lat);
        const lon = numberOrNull(draft.center.lon);

        if (lat === null && lon === null) {
            payload.center = null;
        } else if (lat === null || lon === null) {
            throw new Error("Центр поиска: укажите и широту, и долготу.");
        } else if (lat < -90 || lat > 90 || lon < -180 || lon > 180) {
            throw new Error("Центр поиска: координаты вне допустимого диапазона.");
        } else {
            payload.center = { lat, lon };
        }
    }

    if (dirty.has("max_radius_km")) {
        const radius = numberOrNull(draft.max_radius_km);

        if (radius !== null && radius <= 0) {
            throw new Error("Максимальный радиус должен быть больше нуля.");
        }

        payload.max_radius_km = radius;
    }

    if (dirty.has("use_network")) {
        payload.use_network = Boolean(draft.use_network);
    }

    return payload;
}


function confidenceColor(confidence) {
    const value = Number(confidence);

    if (!Number.isFinite(value)) {
        return "#868e96";
    }

    if (value >= 0.7) {
        return "#2f9e44";
    }

    if (value >= 0.45) {
        return "#f08c00";
    }

    return "#868e96";
}


function polygonStyle(layer) {
    switch (layer) {
        case "frame":
            return {
                color: LAYER_META.frame.color,
                weight: 1.5,
                dashArray: "6 6",
                fill: false,
            };
        case "region":
            return {
                color: LAYER_META.region.color,
                weight: 1.5,
                dashArray: "4 4",
                fillOpacity: 0.04,
            };
        case "band":
            return {
                color: LAYER_META.band.color,
                weight: 1,
                fillOpacity: 0.1,
            };
        case "zone_intersection":
            return {
                color: LAYER_META.zone_intersection.color,
                weight: 2,
                dashArray: "2 4",
                fillOpacity: 0.16,
            };
        case "excluded":
            return {
                color: LAYER_META.excluded.color,
                weight: 1,
                fillOpacity: 0.18,
            };
        case "area":
            return {
                color: LAYER_META.area.color,
                weight: 2.5,
                fillOpacity: 0.12,
            };
        case "candidate_area":
            return {
                color: LAYER_META.candidate_area.color,
                weight: 1,
                dashArray: "3 3",
                fillOpacity: 0.05,
            };
        default:
            return {};
    }
}


function popupContent(properties) {
    const node = document.createElement("div");
    const title = document.createElement("strong");

    title.textContent = properties.label || properties.id || "Кандидат";
    node.append(title);

    const rows = [];

    if (properties.group) {
        rows.push(`группа: ${properties.group}`);
    }

    if (Number.isFinite(Number(properties.confidence))) {
        rows.push(`уверенность: ${Math.round(Number(properties.confidence) * 100)}%`);
    }

    if (Number.isFinite(Number(properties.radius_km))) {
        rows.push(`радиус: ${Number(properties.radius_km)} км`);
    }

    if (properties.in_area === false) {
        rows.push("вне суженной области");
    }

    if (properties.excluded) {
        rows.push("исключён вручную");
    }

    if (Number.isFinite(Number(properties.timestamp))) {
        rows.push(`кадр: ${formatTime(Number(properties.timestamp))}`);
    }

    if (properties.next_check) {
        rows.push(`проверить: ${properties.next_check}`);
    }

    for (const row of rows) {
        const line = document.createElement("div");

        line.className = "map-search__popup-row";
        line.textContent = row;
        node.append(line);
    }

    return node;
}


export default function MapSearchPanel({ job }) {
    const jobId = job?.id;
    const stage = job?.stages?.map_localization;
    const stageKey = [
        job?.status,
        stage?.status,
        stage?.result_run_id || "",
        stage?.run_id || "",
    ].join(":");

    const mapNodeRef = useRef(null);
    const mapRef = useRef(null);
    const groupsRef = useRef({});
    const fitKeyRef = useRef("");
    const pickCenterRef = useRef(false);
    const clickRef = useRef(() => {});

    const [payload, setPayload] = useState(null);
    const [draft, setDraft] = useState(() => draftFromFields([]));
    const [dirty, setDirty] = useState(() => new Set());
    const [busy, setBusy] = useState(false);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [pickCenter, setPickCenter] = useState(false);

    pickCenterRef.current = pickCenter;


    const applyPayload = useCallback((data) => {
        setPayload(data);
        setDraft(draftFromFields(data?.result?.inputs?.fields));
        setDirty(new Set());
    }, []);


    const reload = useCallback(async () => {
        if (!jobId) {
            return;
        }

        setLoading(true);
        setError("");

        try {
            applyPayload(await fetchMapSearch(jobId));
        } catch (requestError) {
            setError(requestError.message || "Не удалось загрузить привязку к карте.");
        } finally {
            setLoading(false);
        }
    }, [jobId, applyPayload]);


    useEffect(() => {
        reload();
    }, [reload, stageKey]);


    const originals = useMemo(() => {
        const values = payload?.result?.inputs?.values || {};

        return {
            place_queries: asList(values.place_queries),
            road_posts: asList(values.road_posts),
        };
    }, [payload]);


    const setField = useCallback((id, value) => {
        setDraft((current) => ({ ...current, [id]: value }));
        setDirty((current) => new Set(current).add(id));
        setNotice("");
    }, []);


    const submit = async (event) => {
        event.preventDefault();

        if (!jobId) {
            return;
        }

        let body;

        try {
            body = buildPayload(draft, dirty, originals);
        } catch (validationError) {
            setError(validationError.message);
            return;
        }

        if (!Object.keys(body).length) {
            setError("Измените хотя бы одно поле, чтобы пересчитать привязку.");
            return;
        }

        setBusy(true);
        setError("");
        setNotice("");

        try {
            const data = await updateMapSearch(jobId, body);
            applyPayload({ status: "completed", result: data, overrides: body });
            setNotice("Привязка пересчитана по полям ввода.");
        } catch (requestError) {
            setError(requestError.message || "Не удалось пересчитать привязку.");
        } finally {
            setBusy(false);
        }
    };


    const resetOverrides = async () => {
        if (!jobId) {
            return;
        }

        setBusy(true);
        setError("");
        setNotice("");

        try {
            await clearMapSearchOverrides(jobId);
            await reload();
            setNotice("Ручные правки сброшены: поля заполнены из видео.");
        } catch (requestError) {
            setError(requestError.message || "Не удалось сбросить ручные правки.");
        } finally {
            setBusy(false);
        }
    };


    // ── карта ────────────────────────────────────────────

    useEffect(() => {
        if (!mapNodeRef.current || mapRef.current) {
            return undefined;
        }

        const map = L.map(mapNodeRef.current, {
            center: [57.0, 35.6],
            zoom: 6,
            zoomControl: true,
        });

        mapRef.current = map;

        L.tileLayer(OSM_URL, {
            maxZoom: 19,
            attribution: "© OpenStreetMap",
        }).addTo(map);

        L.control.scale({ imperial: false }).addTo(map);

        const groups = {};

        for (const layer of LAYER_ORDER) {
            groups[layer] = L.layerGroup().addTo(map);
        }

        groupsRef.current = groups;

        L.control.layers(
            null,
            Object.fromEntries(
                LAYER_ORDER.map((layer) => [
                    LAYER_META[layer].label,
                    groups[layer],
                ]),
            ),
            { collapsed: true },
        ).addTo(map);

        map.on("click", (event) => clickRef.current(event));

        // Карта внутри сетки панели: размер известен после layout.
        window.setTimeout(() => map.invalidateSize(), 0);

        return () => {
            map.remove();
            mapRef.current = null;
            groupsRef.current = {};
        };
    }, []);


    clickRef.current = (event) => {
        if (!pickCenterRef.current) {
            return;
        }

        setPickCenter(false);
        setField("center", {
            lat: event.latlng.lat.toFixed(5),
            lon: event.latlng.lng.toFixed(5),
        });
        setNotice("Центр поиска задан с карты: нажмите «Пересчитать».");
    };


    useEffect(() => {
        const map = mapRef.current;
        const groups = groupsRef.current;

        if (!map || !groups.target) {
            return;
        }

        for (const group of Object.values(groups)) {
            group.clearLayers();
        }

        const geojson = payload?.result?.geojson;
        const bounds = L.latLngBounds([]);

        for (const feature of asList(geojson?.features)) {
            const layer = feature?.properties?.layer;
            const group = groups[layer];

            if (!group || !feature?.geometry) {
                continue;
            }

            L.geoJSON(feature, {
                style: () => polygonStyle(layer),
                pointToLayer: (item, latlng) => {
                    if (layer === "target") {
                        return L.circleMarker(latlng, {
                            radius: 11,
                            color: LAYER_META.target.color,
                            weight: 3,
                            fillColor: LAYER_META.target.color,
                            fillOpacity: 0.35,
                        });
                    }

                    const color = confidenceColor(
                        item.properties?.confidence,
                    );

                    return L.circleMarker(latlng, {
                        radius: 7,
                        color,
                        weight: 2,
                        fillColor: color,
                        fillOpacity: 0.35,
                    });
                },
                onEachFeature: (item, node) => {
                    node.bindPopup(popupContent(item.properties || {}));
                },
            }).addTo(group);

            try {
                bounds.extend(L.geoJSON(feature).getBounds());
            } catch {
                // Точка без валидных координат — рамку не расширяем.
            }
        }

        const fitKey = [
            payload?.result?.resolution,
            payload?.result?.area?.bbox?.join(","),
            payload?.result?.frame?.bbox?.join(","),
        ].join("|");

        if (bounds.isValid() && fitKey !== fitKeyRef.current) {
            fitKeyRef.current = fitKey;
            map.fitBounds(bounds, { padding: [24, 24], maxZoom: 13 });
        }
    }, [payload]);


    // ── рендер ───────────────────────────────────────────

    if (!jobId) {
        return null;
    }

    const result = payload?.result || {};
    const resolution = result.resolution || "pending";
    const coordinates = result.coordinates || null;
    const area = result.area || null;
    const fields = asList(result.inputs?.fields);
    const values = result.inputs?.values || {};
    const sources = result.inputs?.sources || {};
    const notes = [
        ...asList(result.degradations),
        ...asList(result.inputs?.notes),
    ].filter((note, index, list) => list.indexOf(note) === index);
    const plan = asList(result.plan);
    const conflicts = asList(result.conflicts);
    const links = asList(result.external_links);
    const status = payload?.status || stage?.status || "pending";

    const field = (id) => fields.find((item) => item.id === id) || null;
    const sourceLabel = (id) => (
        dirty.has(id) ? SOURCE_LABELS.user : SOURCE_LABELS[sources[id]] || "—"
    );

    const coordinateText = coordinates
        ? `${Number(coordinates.lat).toFixed(5)}, ${Number(coordinates.lon).toFixed(5)}`
        : "";


    return (
        <section className="panel map-search-panel" aria-labelledby="map-search-title">
            <div className="section-row">
                <div>
                    <h2 id="map-search-title">Карта и область поиска</h2>
                    <p className="muted">
                        Завершающая стадия: собирает GPS, топонимы и км-столбы
                        из предыдущих шагов и выводит точку съёмки либо
                        область, внутри которой нужно искать.
                    </p>
                </div>

                <span className={`map-search-panel__status is-${status}`}>
                    {RESOLUTION_TITLES[resolution] || resolution}
                </span>
            </div>

            {loading && <p className="muted">Загружаю привязку…</p>}

            {error && (
                <p className="map-search-panel__error" role="alert">
                    {error}
                </p>
            )}

            {notice && <p className="muted">{notice}</p>}

            {result.summary && (
                <p className="map-search-panel__summary">{result.summary}</p>
            )}

            <div className="map-search-panel__result">
                <div>
                    <span className="map-search-panel__result-label">
                        {resolution === "point" ? "Координаты" : "Область"}
                    </span>

                    {resolution === "point" && coordinates ? (
                        <>
                            <strong className="map-search-panel__coords">
                                {coordinateText}
                            </strong>
                            <small>
                                ±{coordinates.radius_km} км
                                {coordinates.label ? ` · ${coordinates.label}` : ""}
                            </small>
                        </>
                    ) : area?.bbox ? (
                        <>
                            <strong className="map-search-panel__coords">
                                {Number(area.side_km).toFixed(1)} км по большей стороне
                            </strong>
                            <small>
                                bbox: {area.bbox.map((value) => Number(value).toFixed(3)).join(", ")}
                                {Number.isFinite(Number(area.area_km2))
                                    ? ` · ${Math.round(Number(area.area_km2))} км²`
                                    : ""}
                            </small>
                        </>
                    ) : (
                        <small>Поля пусты: заполните форму ниже.</small>
                    )}
                </div>

                <div>
                    <span className="map-search-panel__result-label">Уверенность</span>
                    <strong>
                        {result.confidence_label
                            || (Number.isFinite(Number(result.confidence))
                                ? `${Math.round(Number(result.confidence) * 100)}%`
                                : "—")}
                    </strong>
                    {Number.isFinite(Number(result.narrowing?.factor)) && (
                        <small>
                            сужение в {result.narrowing.factor}× от начальной рамки
                        </small>
                    )}
                </div>

                <div>
                    <span className="map-search-panel__result-label">Кандидаты</span>
                    <strong>{asList(result.candidates).length}</strong>
                    <small>
                        полос широт: {asList(result.bands).length}
                    </small>
                </div>
            </div>

            {links.length > 0 && (
                <div className="map-search-panel__links">
                    {links.map((link) => (
                        <a
                            key={link.url}
                            href={link.url}
                            target="_blank"
                            rel="noreferrer"
                        >
                            {link.title}
                        </a>
                    ))}
                </div>
            )}

            <div className="map-search-panel__map" ref={mapNodeRef} />

            <div className="map-search-panel__legend">
                {LAYER_ORDER.map((layer) => (
                    <span key={layer}>
                        <i style={{ background: LAYER_META[layer].color }} />
                        {LAYER_META[layer].label}
                    </span>
                ))}
            </div>

            <KodaFlowPanel jobId={jobId} onApplied={applyPayload} />

            <form className="map-search-panel__form" onSubmit={submit}>
                <div className="section-row">
                    <h3>Поля ввода</h3>

                    <div className="toolbar">
                        <button
                            type="button"
                            className={`button ${pickCenter ? "button-primary" : "button-ghost"}`}
                            onClick={() => setPickCenter((value) => !value)}
                        >
                            {pickCenter ? "Кликните по карте…" : "Указать центр на карте"}
                        </button>

                        <button
                            type="button"
                            className="button button-ghost"
                            onClick={resetOverrides}
                            disabled={busy}
                        >
                            Сбросить ручные правки
                        </button>

                        <Button type="submit" variant="primary" disabled={busy}>
                            {busy ? "Считаю…" : "Пересчитать"}
                        </Button>
                    </div>
                </div>

                <p className="muted">
                    Поля заполняются по мере анализа. Ручное значение
                    приоритетнее: сбросьте правки, чтобы вернуться
                    к автоматическому заполнению.
                </p>

                <div className="map-search-panel__fields">
                    <label className="map-search-panel__field">
                        <span>
                            Топонимы и адреса
                            <em>{sourceLabel("place_queries")}</em>
                        </span>
                        <textarea
                            rows={3}
                            value={draft.place_queries}
                            placeholder="Одна строка — одно название"
                            onChange={(event) => setField("place_queries", event.target.value)}
                        />
                        <small>{field("place_queries")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Регион / район
                            <em>{sourceLabel("region_query")}</em>
                        </span>
                        <input
                            type="text"
                            value={draft.region_query}
                            placeholder="Тверская область"
                            onChange={(event) => setField("region_query", event.target.value)}
                        />
                        <small>{field("region_query")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Км-столбы и номера дорог
                            <em>{sourceLabel("road_posts")}</em>
                        </span>
                        <textarea
                            rows={2}
                            value={draft.road_posts}
                            placeholder="Р-132, 45 км"
                            onChange={(event) => setField("road_posts", event.target.value)}
                        />
                        <small>{field("road_posts")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Полоса широт
                            <em>{sourceLabel("latitude_band")}</em>
                        </span>
                        <div className="map-search-panel__pair">
                            <input
                                type="number"
                                step="0.1"
                                value={draft.latitude_band.from}
                                placeholder="от"
                                onChange={(event) => setField(
                                    "latitude_band",
                                    { ...draft.latitude_band, from: event.target.value },
                                )}
                            />
                            <input
                                type="number"
                                step="0.1"
                                value={draft.latitude_band.to}
                                placeholder="до"
                                onChange={(event) => setField(
                                    "latitude_band",
                                    { ...draft.latitude_band, to: event.target.value },
                                )}
                            />
                        </div>
                        <small>{field("latitude_band")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Окно даты съёмки
                            <em>{sourceLabel("date_window")}</em>
                        </span>
                        <div className="map-search-panel__pair">
                            <input
                                type="date"
                                value={draft.date_window.from}
                                onChange={(event) => setField(
                                    "date_window",
                                    { ...draft.date_window, from: event.target.value },
                                )}
                            />
                            <input
                                type="date"
                                value={draft.date_window.to}
                                onChange={(event) => setField(
                                    "date_window",
                                    { ...draft.date_window, to: event.target.value },
                                )}
                            />
                        </div>
                        <small>{field("date_window")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Страна
                            <em>{sourceLabel("country")}</em>
                        </span>
                        <input
                            type="text"
                            value={draft.country}
                            placeholder="Россия"
                            onChange={(event) => setField("country", event.target.value)}
                        />
                        <small>{field("country")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Ландшафт
                            <em>{sourceLabel("landscape")}</em>
                        </span>
                        <input
                            type="text"
                            value={draft.landscape}
                            placeholder={LANDSCAPE_HINT}
                            onChange={(event) => setField("landscape", event.target.value)}
                        />
                        <small>
                            {field("landscape")?.hint}
                            {" "}
                            Коды: {LANDSCAPE_HINT}.
                        </small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Максимальный радиус, км
                            <em>{sourceLabel("max_radius_km")}</em>
                        </span>
                        <input
                            type="number"
                            min="1"
                            step="1"
                            value={draft.max_radius_km}
                            placeholder="без ограничения"
                            onChange={(event) => setField("max_radius_km", event.target.value)}
                        />
                        <small>{field("max_radius_km")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Центр поиска
                            <em>{sourceLabel("center")}</em>
                        </span>
                        <div className="map-search-panel__pair">
                            <input
                                type="number"
                                step="0.00001"
                                value={draft.center.lat}
                                placeholder="широта"
                                onChange={(event) => setField(
                                    "center",
                                    { ...draft.center, lat: event.target.value },
                                )}
                            />
                            <input
                                type="number"
                                step="0.00001"
                                value={draft.center.lon}
                                placeholder="долгота"
                                onChange={(event) => setField(
                                    "center",
                                    { ...draft.center, lon: event.target.value },
                                )}
                            />
                        </div>
                        <small>{field("center")?.hint}</small>
                    </label>

                    <label className="map-search-panel__field">
                        <span>
                            Исключить области
                            <em>{sourceLabel("exclude_areas")}</em>
                        </span>
                        <textarea
                            rows={2}
                            value={draft.exclude_areas}
                            placeholder="37.10, 56.20, 37.40, 56.40"
                            onChange={(event) => setField("exclude_areas", event.target.value)}
                        />
                        <small>
                            {field("exclude_areas")?.hint}
                            {" "}
                            Одна строка: запад, юг, восток, север.
                        </small>
                    </label>

                    <label className="map-search-panel__field map-search-panel__field--wide">
                        <span>
                            Использовать Nominatim и OSM
                            <em>{sourceLabel("use_network")}</em>
                        </span>
                        <input
                            type="checkbox"
                            checked={draft.use_network}
                            onChange={(event) => setField("use_network", event.target.checked)}
                        />
                        <small>{field("use_network")?.hint}</small>
                    </label>
                </div>

                {values.gps_points?.length > 0 && (
                    <p className="muted">
                        GPS из метаданных: {asList(values.gps_points).length} точек —
                        это улика уровня 1, точнее полей формы.
                    </p>
                )}
            </form>

            {conflicts.length > 0 && (
                <div className="map-search-panel__block">
                    <h3>Противоречия улик</h3>
                    <ul>
                        {conflicts.map((item) => (
                            <li key={`${item.kind}-${item.detail}`}>{item.detail}</li>
                        ))}
                    </ul>
                </div>
            )}

            {plan.length > 0 && (
                <div className="map-search-panel__block">
                    <h3>План проверки</h3>
                    <ul>
                        {plan.map((item, index) => (
                            <li key={`${item.kind}-${item.title}-${index}`}>
                                <strong>{item.title}</strong>
                                {item.detail ? ` — ${item.detail}` : ""}
                            </li>
                        ))}
                    </ul>
                </div>
            )}

            {notes.length > 0 && (
                <details className="map-search-panel__details">
                    <summary>Ограничения и деградации</summary>
                    <ul>
                        {notes.map((note) => (
                            <li key={note}>{note}</li>
                        ))}
                    </ul>
                </details>
            )}
        </section>
    );
}
