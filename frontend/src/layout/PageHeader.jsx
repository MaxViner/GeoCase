import Logo from "../components/ui/Logo";
import { Link } from "react-router-dom";
import './PageHeader.css'

export default function PageHeader() {
    return (
        <header className="page-header">
            <div className="page-header__left">
               <Link to="/">Анализ видео</Link>
            </div>

            <nav className="page-header__nav">
                <Link to="/map">Ghost Map</Link>
                <Link to="/dev">Панель Разработчика</Link>
            </nav>
        </header>
    );
}