import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import { fetchJobs } from "../../api/jobs.js";
import {
    fetchGeoMatch,
    geoMatchSketchUrl,
    runGeoMatch,
} from "../../api/dev.js";
import "../../styles/dev.css";


const OSM_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TVER = [57.0, 35.9];


function channelLabel(channels) {
    const names = {
        bev: "форма местности",
        text: "текстовые улики",
    };

    return (channels || [])
        .map((item) => names[item] || item)
        .join(" + ");
}


function CandidateRow({ item }) {
    return (
        <tr>
            <td>{item.label || item.id}</td>
            <td>
                {Number(item.lat).toFixed(5)},{" "}
                {Number(item.lon).toFixed(5)}
            </td>
            <td>{item.radius_km ? `${item.radius_km} км` : "—"}</td>
            <td>{channelLabel(item.channels)}</td>
            <td>{item.confidence ?? "—"}</td>
        </tr>
    );
}


export default function GeoMatchPage() {
    const [jobs, setJobs] = useState([]);
    const [jobId, setJobId] = useState("");
    const [state, setState] = useState(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const [stamp, setStamp] = useState(Date.now());
    const mapRef = useRef(null);
    const mapNode = useRef(null);
    const layerRef = useRef(null);

    useEffect(() => {
        fetchJobs()
            .then((payload) => {
                const items = payload?.jobs || payload || [];
                setJobs(items);

                if (items.length && !jobId) {
                    setJobId(items[0].id || items[0].job_id);
                }
            })
            .catch((reason) => setError(String(reason.message || reason)));
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    useEffect(() => {
        if (!mapNode.current || mapRef.current) {
            return;
        }

        const map = L.map(mapNode.current, {
            center: TVER,
            zoom: 8,
            scrollWheelZoom: true,
        });

        L.tileLayer(OSM_URL, {
            maxZoom: 18,
            attribution: "&copy; OpenStreetMap",
        }).addTo(map);

        layerRef.current = L.layerGroup().addTo(map);
        mapRef.current = map;

        return () => {
            map.remove();
            mapRef.current = null;
        };
    }, []);

    const result = state?.result || {};

    useEffect(() => {
        const map = mapRef.current;
        const layer = layerRef.current;

        if (!map || !layer) {
            return;
        }

        layer.clearLayers();

        const candidates = result.candidates || [];
        const points = [];

        candidates.forEach((item) => {
            if (item.lat == null || item.lon == null) {
                return;
            }

            const marker = L.circleMarker([item.lat, item.lon], {
                radius: 7,
                color: "#1d4ed8",
                weight: 2,
                fillColor: "#93c5fd",
                fillOpacity: 0.8,
            });

            marker.bindPopup(
                `<strong>${item.label || item.id}</strong><br>`
                + `каналы: ${channelLabel(item.channels)}<br>`
                + `уверенность: ${item.confidence ?? "—"}`
            );
            marker.addTo(layer);
            points.push([item.lat, item.lon]);
        });

        if (points.length === 1) {
            map.setView(points[0], 11);
        } else if (points.length > 1) {
            map.fitBounds(points, { padding: [30, 30] });
        }
    }, [result.candidates]);

    async function load() {
        if (!jobId) {
            return;
        }

        setBusy(true);
        setError("");

        try {
            const payload = await fetchGeoMatch(jobId);
            setState(payload);
            setStamp(Date.now());
        } catch (reason) {
            setError(String(reason.message || reason));
        } finally {
            setBusy(false);
        }
    }

    async function recompute() {
        if (!jobId) {
            return;
        }

        setBusy(true);
        setError("");

        try {
            const payload = await runGeoMatch(jobId);
            setState({ status: "completed", result: payload });
            setStamp(Date.now());
        } catch (reason) {
            setError(String(reason.message || reason));
        } finally {
            setBusy(false);
        }
    }

    return (
        <>
            <section className="panel">
                <h2>Сопоставление BEV с OSM</h2>

                <p className="muted">
                    Скетч местности строится по маскам дорог, рек и угодий,
                    затем сравнивается с векторной картой. Итог сводит
                    геометрию и текстовые улики в один кандидат.
                </p>

                <div className="dev-toolbar">
                    <select
                        value={jobId}
                        onChange={(event) => setJobId(event.target.value)}
                    >
                        <option value="">Выберите задание</option>
                        {jobs.map((job) => (
                            <option
                                key={job.id || job.job_id}
                                value={job.id || job.job_id}
                            >
                                {job.filename || job.id || job.job_id}
                            </option>
                        ))}
                    </select>

                    <button
                        type="button"
                        className="secondary"
                        onClick={load}
                        disabled={busy || !jobId}
                    >
                        Загрузить
                    </button>

                    <button
                        type="button"
                        className="primary"
                        onClick={recompute}
                        disabled={busy || !jobId}
                    >
                        {busy ? "Считаю…" : "Пересчитать"}
                    </button>
                </div>

                {error && <p className="error">{error}</p>}

                {state && (
                    <p className="muted">
                        Статус: <strong>{state.status}</strong>
                        {result.summary ? ` · ${result.summary}` : ""}
                        {state.error ? ` · ${state.error}` : ""}
                    </p>
                )}
            </section>

            {result.sketch && (
                <section className="panel">
                    <h2>Скетч и каналы</h2>

                    <ul className="insight-list">
                        <li>
                            Линий: {result.sketch.polylines}, полигонов:{" "}
                            {result.sketch.polygons}, якорей:{" "}
                            {result.sketch.points}
                        </li>
                        <li>
                            Длина: {result.sketch.length_m} м; типы:{" "}
                            {(result.sketch.kinds || []).join(", ") || "—"}
                        </li>
                        <li>
                            Маски: <strong>{result.mask_source}</strong>
                            {result.mask_source !== "segformer"
                                && " (fallback — результат грубее)"}
                        </li>
                        <li>
                            BEV: {result.bev_status}
                            {result.bev_tiles_checked
                                ? `, тайлов проверено: ${result.bev_tiles_checked}`
                                : ""}
                        </li>
                        <li>
                            Текстовый канал:{" "}
                            {result.text_channel?.available
                                ? `кандидатов ${result.text_channel.candidates}`
                                : "нет данных"}
                        </li>
                    </ul>

                    {result.degradations?.length > 0 && (
                        <div className="dev-card dev-card--error">
                            {result.degradations.map((item) => (
                                <p key={item}>{item}</p>
                            ))}
                        </div>
                    )}

                    {result.sketch_png && (
                        <div className="dev-image">
                            <img
                                src={geoMatchSketchUrl(jobId, stamp)}
                                alt="BEV-скетч поверх OSM"
                            />
                        </div>
                    )}
                </section>
            )}

            <section className="panel">
                <h2>Кандидаты</h2>

                <div ref={mapNode} className="dev-map-frame" />

                {(result.candidates || []).length === 0 ? (
                    <p className="muted">
                        Кандидатов нет: стадия не выполнена или данных
                        недостаточно.
                    </p>
                ) : (
                    <table className="dev-table">
                        <thead>
                            <tr>
                                <th>Кандидат</th>
                                <th>Координаты</th>
                                <th>Радиус</th>
                                <th>Каналы</th>
                                <th>Уверенность</th>
                            </tr>
                        </thead>
                        <tbody>
                            {result.candidates.map((item) => (
                                <CandidateRow
                                    key={item.id || `${item.lat},${item.lon}`}
                                    item={item}
                                />
                            ))}
                        </tbody>
                    </table>
                )}

                {(result.conflicts || []).length > 0 && (
                    <div className="dev-card dev-card--error">
                        <strong>Расхождения каналов</strong>
                        {result.conflicts.map((item, index) => (
                            <p key={`${item.kind}-${index}`}>
                                {item.kind}: {item.label} ·{" "}
                                {item.distance_km == null
                                    ? "расстояние неизвестно"
                                    : `${item.distance_km} км`}
                            </p>
                        ))}
                    </div>
                )}
            </section>
        </>
    );
}
