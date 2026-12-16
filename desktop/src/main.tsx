import { createRoot } from 'react-dom/client';
import './styles.css';
import { App } from './App';
import { init, fail } from './actions';
import { flushPendingWrites } from './ui';
import { bridge } from './api';

if (window.papercraft.platform === 'darwin') document.documentElement.classList.add('mac');
createRoot(document.getElementById('root')!).render(<App />);
init().catch(fail);
bridge.onFlush(() => flushPendingWrites());
