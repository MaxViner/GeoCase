import { Link } from "react-router-dom";

export default function Logo() {
    return (
        <Link to="/" className="site-logo" aria-label="На главную">
            <img src="/LOGO.jpg" alt="Логотип" className="site-logo__image" />
        </Link>
    );
}