import './optionToggle.css'

export default function OptionToggle({
    checked,
    disabled = false,
    onChange,
    title,
    description,
}) {
    return (
        <label className={`option-toggle${disabled ? " is-disabled" : ""}`}>
            <input
                type="checkbox"
                checked={checked}
                disabled={disabled}
                onChange={onChange}
            />


            <span className="option-toggle-control">
                <span className="option-toggle-marker" />
            </span>


            <span className="option-toggle-content">
                <span className="option-toggle-title">
                    {title}
                </span>


                {description ? (
                    <span className="option-toggle-description">
                        {description}
                    </span>
                ) : null}
            </span>
        </label>
    );
}