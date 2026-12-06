import { useCallback, useEffect, useState } from "react";
import { aiProviders, aiSelect, aiStatus } from "../../../api/jobs.js";
import "./aiProviderSelector.css";

const DEFAULT_LABELS = {
    zveno: "Zveno AI · бесплатно",
    routerapi: "RouterAPI · платно",
    koda: "Koda Desktop · локально",
};

const SEP = "|";

export default function AIProviderSelector() {
    const [status, setStatus] = useState(null);
    const [providers, setProviders] = useState({});
    const [labels, setLabels] = useState(DEFAULT_LABELS);
    const [selection, setSelection] = useState("");
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");

    const load = useCallback(async () => {
        try {
            const [statusRes, providersRes] = await Promise.all([
                aiStatus(),
                aiProviders(),
            ]);

            setStatus(statusRes);

            // Новый формат ответа: {providers: {...}, labels: {...}}
            if (providersRes && "providers" in providersRes) {
                setProviders(providersRes.providers || {});
                setLabels({ ...DEFAULT_LABELS, ...providersRes.labels });
            } else {
                // Старый формат: просто объект с провайдерами
                setProviders(providersRes || {});
            }

            if (statusRes?.provider && statusRes?.model) {
                setSelection(
                    `${statusRes.provider}${SEP}${statusRes.model}`,
                );
            }
        } catch (e) {
            setError(e.message);
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        load();
    }, [load]);

    const apply = async () => {
        if (!selection) {
            return;
        }

        const [provider, model] = selection.split(SEP);

        setSaving(true);
        setError("");
        setNotice("");

        try {
            const result = await aiSelect(provider, model);

            setNotice(
                `Активна модель: ${result.model}`,
            );

            await load();
        } catch (e) {
            setError(e.message);
        } finally {
            setSaving(false);
        }
    };

    if (loading) {
        return (
            <div className="ai-provider">
                <p className="ai-provider__muted">
                    Загрузка AI-настроек…
                </p>
            </div>
        );
    }

    const groups = Object.entries(providers);

    return (
        <div className="ai-provider">
            <div className="ai-provider__head">
                <span className="ai-provider__title">
                    AI-провайдер
                </span>

                {status?.configured ? (
                    <span className="ai-provider__ok">
                        настроен · {status.model}
                    </span>
                ) : (
                    <span className="ai-provider__warn">
                        не настроен
                    </span>
                )}
            </div>

            <div className="ai-provider__row">
                <select
                    className="ai-provider__select"
                    value={selection}
                    onChange={(event) =>
                        setSelection(event.target.value)
                    }
                    disabled={saving}
                >
                    {groups.map(([provider, info]) => (
                        <optgroup
                            key={provider}
                            label={
                                labels[provider]
                                || DEFAULT_LABELS[provider]
                                || provider
                            }
                        >
                            {(info?.models || []).map((model) => (
                                <option
                                    key={`${provider}${SEP}${model.id}`}
                                    value={`${provider}${SEP}${model.id}`}
                                    disabled={!info?.available}
                                >
                                    {model.name || model.id}
                                    {model.vision ? " · vision" : ""}
                                </option>
                            ))}
                        </optgroup>
                    ))}
                </select>

                <button
                    type="button"
                    className="ai-provider__apply"
                    onClick={apply}
                    disabled={!selection || saving}
                >
                    {saving ? "Применяю…" : "Применить"}
                </button>
            </div>

            {notice && (
                <p className="ai-provider__notice">{notice}</p>
            )}

            {error && (
                <p className="ai-provider__error">{error}</p>
            )}
        </div>
    );
}
