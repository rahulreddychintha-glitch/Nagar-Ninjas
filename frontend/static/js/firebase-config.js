/* Nagar Ninjas — Centralized Firebase Web SDK Configuration (Public values only) */
import { initializeApp, getApps } from 'https://www.gstatic.com/firebasejs/10.14.1/firebase-app.js';
import { getAuth } from 'https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js';

const fallbackConfig = {
  apiKey: 'AIzaSyBLMVwgzl16c7UkyGDeeCBSS1HQ8TjMUkE',
  authDomain: 'nagar-ninjas.firebaseapp.com',
  projectId: 'nagar-ninjas',
  storageBucket: 'nagar-ninjas.firebasestorage.app',
  messagingSenderId: '680618050692',
  appId: '1:680618050692:web:60a2709738e09ccf31aed1',
  measurementId: 'G-8LH6711S8V',
};

export const firebaseConfig = (window.NN_FIREBASE_CONFIG && window.NN_FIREBASE_CONFIG.apiKey)
  ? window.NN_FIREBASE_CONFIG
  : fallbackConfig;

export const EMAIL_FOR_SIGNIN_KEY = 'nn_email_for_signin';

export const app = getApps().length ? getApps()[0] : initializeApp(firebaseConfig);
export const auth = getAuth(app);
