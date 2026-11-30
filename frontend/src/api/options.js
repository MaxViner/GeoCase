export async function fetchOptionSchema() {
    const response = await fetch("/api/options");

    if (!response.ok) {
        throw new Error("Не удалось получить схему параметров анализа.");
    }

    return response.json();
}


export function defaultsFromSchema(schema) {
    const parameters = Array.isArray(schema?.parameters)
        ? schema.parameters
        : [];

    return Object.fromEntries(
        parameters.map((parameter) => [
            parameter.id,
            parameter.default,
        ]),
    );
}


export function isParameterEnabled(parameter, options) {
    const dependency = parameter?.depends_on;

    if (!dependency) {
        return true;
    }

    return Boolean(options?.[dependency]);
}
