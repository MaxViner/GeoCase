import { useEffect, useId, useRef, useState } from "react";
import UploadOptions from "./UploadOptions.jsx";
import UploadSettings from "./UploadSettings.jsx";
import UploadActions from "./UploadActions.jsx";
import AIProviderSelector from "../aiProviderSelector/AIProviderSelector.jsx";
import {
    defaultsFromSchema,
    fetchOptionSchema,
} from "../../../api/options.js";
import './uploadpanelStyles.css'



export default function UploadPanel({
    uploading,
    uploadProgress,
    preparing,
    prepareProgress,
    prepareMessage,
    onUpload,
}) {
    const panelId = useId();
    const contentId = `${panelId}-content`;

    const fileInputRef = useRef(null);




    const [isExpanded, setIsExpanded] = useState(true);




    const [file, setFile] = useState(null);




    const [schema, setSchema] = useState(null);
    const [schemaError, setSchemaError] = useState("");
    const [options, setOptions] = useState({});


    useEffect(() => {
        let active = true;

        fetchOptionSchema()
            .then((value) => {
                if (!active) {
                    return;
                }

                setSchema(value);
                setOptions((current) => ({
                    ...defaultsFromSchema(value),
                    ...current,
                }));
            })
            .catch((error) => {
                if (active) {
                    setSchemaError(error.message);
                }
            });

        return () => {
            active = false;
        };
    }, []);




    const setOption = (name, value) =>
        setOptions((current) => {
            const next = {
                ...current,
                [name]: value,
            };

            // Зависимый подэтап выключается вместе с этапом, иначе
            // бэкенд справедливо отклонит комбинацию как конфликт.
            for (const parameter of schema?.parameters || []) {
                if (parameter.depends_on === name && !value) {
                    next[parameter.id] = false;
                }
            }

            return next;
        });




    const toggleExpanded = () =>
        setIsExpanded((current) => !current);




    const parameters = schema?.parameters || [];
    const stageParameters = parameters.filter(
        (parameter) => parameter.group === "stages",
    );
    const settingParameters = parameters.filter(
        (parameter) => parameter.group === "settings",
    );




    const status = uploading
        ? `Загрузка ${uploadProgress}%`
        : preparing
            ? `Подготовка ${prepareProgress}%`
            : file
                ? file.name
                : "Видео не выбрано";




    return (
        <section className="panel upload-panel">
            <div className="upload-panel-header">
                <div className="upload-panel-title">
                    <h2>Панель загрузки видео</h2>




                    <p className="muted upload-panel-status">
                        {status}
                    </p>
                </div>




                <button
                    type="button"
                    className="upload-panel-toggle"
                    onClick={toggleExpanded}
                    aria-expanded={isExpanded}
                    aria-controls={contentId}
                >
                    <span className="upload-panel-toggle-label">
                        {isExpanded ? "Свернуть" : "Развернуть"}
                    </span>




                    <span
                        className="upload-panel-toggle-icon"
                        aria-hidden="true"
                    >
                        <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                        >
                            <polyline points="6 9 12 15 18 9" />
                        </svg>
                    </span>
                </button>
            </div>




            <div
                id={contentId}
                className={`upload-panel-content${
                    isExpanded ? " is-expanded" : ""
                }`}
            >
                <div className="upload-panel-content-inner">
                    <form
                        onSubmit={(event) => {
                            event.preventDefault();

                            if (!schema) {
                                return;
                            }

                            onUpload({
                                file,
                                options,
                            });
                            setIsExpanded(false);
                        }}
                    >
                        <input
                            ref={fileInputRef}
                            type="file"
                            accept="video/*"
                            required
                            onChange={(event) =>
                                setFile(
                                    event.target.files?.[0]
                                    || null,
                                )
                            }
                        />







                        <UploadActions
                            uploading={uploading}
                            uploadProgress={uploadProgress}
                            preparing={preparing}
                            prepareProgress={prepareProgress}
                            prepareMessage={prepareMessage}
                            hasFile={Boolean(file) && Boolean(schema)}
                        />







                        {schemaError ? (
                            <p className="muted">{schemaError}</p>
                        ) : null}


                        <UploadOptions
                            options={options}
                            parameters={stageParameters}
                            onChange={setOption}
                        />







                        <UploadSettings
                            options={options}
                            parameters={settingParameters}
                            onChange={setOption}
                        />

                        <AIProviderSelector />







                        <p className="muted">
                            До 1 ГиБ и 20 минут. GPS и теги
                            читаются из файла без внешних утилит.
                            Первый запуск может скачать модели
                            для речи, текста и сцены.
                        </p>
                    </form>
                </div>
            </div>
        </section>
    );
}