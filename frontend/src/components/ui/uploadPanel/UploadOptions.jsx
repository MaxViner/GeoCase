import OptionToggle from "./optionToggle/OptionToggle.jsx";
import { isParameterEnabled } from "../../../api/options.js";


export default function UploadOptions({
    options,
    parameters = [],
    onChange,
}) {
    return (
        <div className="options">
            {parameters.map((parameter) => (
                <OptionToggle
                    key={parameter.id}
                    checked={Boolean(options[parameter.id])}
                    disabled={!isParameterEnabled(parameter, options)}
                    onChange={(event) =>
                        onChange(
                            parameter.id,
                            event.target.checked,
                        )
                    }
                    title={parameter.label}
                    description={parameter.description}
                />
            ))}
        </div>
    );
}
