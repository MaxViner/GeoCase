function EnumField({ parameter, options, onChange }) {
    const current = String(options[parameter.id] ?? "");

    return (
        <label>
            {parameter.label}

            <select
                value={current}
                onChange={(event) => {
                    const choice = (parameter.choices || []).find(
                        (item) => String(item.value ?? "") === event.target.value,
                    );

                    onChange(
                        parameter.id,
                        choice ? choice.value : null,
                    );
                }}
            >
                {(parameter.choices || []).map((choice) => (
                    <option
                        key={String(choice.value ?? "")}
                        value={String(choice.value ?? "")}
                    >
                        {choice.label}
                    </option>
                ))}
            </select>
        </label>
    );
}


function IntField({ parameter, options, onChange }) {
    return (
        <label>
            {parameter.label} (
            {parameter.minimum ?? 0}–{parameter.maximum ?? "∞"})

            <input
                type="number"
                min={parameter.minimum}
                max={parameter.maximum}
                step={parameter.step ?? 1}
                required
                value={options[parameter.id] ?? ""}
                onChange={(event) => {
                    const { value, valueAsNumber } = event.currentTarget;

                    onChange(
                        parameter.id,
                        value === "" ? "" : valueAsNumber,
                    );
                }}
            />
        </label>
    );
}


export default function UploadSettings({
    options,
    parameters = [],
    onChange,
}) {
    return (
        <div className="form-grid">
            {parameters.map((parameter) => {
                if (parameter.kind === "int") {
                    return (
                        <IntField
                            key={parameter.id}
                            parameter={parameter}
                            options={options}
                            onChange={onChange}
                        />
                    );
                }

                if (parameter.kind === "enum") {
                    return (
                        <EnumField
                            key={parameter.id}
                            parameter={parameter}
                            options={options}
                            onChange={onChange}
                        />
                    );
                }

                return null;
            })}
        </div>
    );
}
