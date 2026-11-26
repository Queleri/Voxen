import React from 'react';
import {createRoot} from 'react-dom/client';
import App from './App';
import './tokens.css';
import './styles.css';
import './desktop.css';
import './interview.css';
import './maintenance.css';
createRoot(document.getElementById('root')!).render(<React.StrictMode><App/></React.StrictMode>);
