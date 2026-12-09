import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './styles/tokens.css';
import './styles/layout.css';
import './styles/whatif.css';
import './styles/checklist.css';
import './styles/expedition.css';
import './styles/provisions.css';
import './styles/hamlet.css';
import './styles/planning.css';
import './styles/drawer.css';
import { App } from './App';

const rootEl = document.getElementById('root');
if (!rootEl) {
  throw new Error('找不到根节点 #root');
}

createRoot(rootEl).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
