import { initializeApp } from "https://www.gstatic.com/firebasejs/13.5.1/firebase-app.js";
import {
  getAuth,
  onAuthStateChanged,
  setPersistence,
  browserLocalPersistence,
  GoogleAuthProvider,
  signInWithRedirect,
  getRedirectResult,
  createUserWithEmailAndPassword,
  signInWithEmailAndPassword,
  sendPasswordResetEmail,
  signOut
} from "https://www.gstatic.com/firebasejs/13.5.1/firebase-auth.js";

let auth = null;
let currentUser = null;
let initError = "";

async function initializeStudioVoiceAuth() {
  try {
    const response = await fetch("/api/config", { cache: "no-store" });
    if (!response.ok) throw new Error("Could not load the sign-in configuration.");
    const config = await response.json();

    if (config.auth_required === false) {
      currentUser = {
        uid: "local-development-user",
        email: "local@studiovoice.invalid",
        displayName: "Local Developer",
        getIdToken: async () => ""
      };
      window.SVAuth = makeAuthFacade();
      dispatchAuthReady();
      return;
    }

    const firebaseConfig = config.firebase || {};
    const required = ["apiKey", "authDomain", "projectId", "appId"];
    const missing = required.filter((key) => !firebaseConfig[key]);
    if (missing.length) {
      throw new Error(
        "Firebase sign-in is not configured. Set STUDIOVOICE_FIREBASE_API_KEY, " +
        "STUDIOVOICE_FIREBASE_AUTH_DOMAIN, FIREBASE_PROJECT_ID and STUDIOVOICE_FIREBASE_APP_ID."
      );
    }

    const app = initializeApp(firebaseConfig);
    auth = getAuth(app);
    await setPersistence(auth, browserLocalPersistence);
    const provider = new GoogleAuthProvider();
    provider.setCustomParameters({ prompt: "select_account" });

    window.SVAuth = {
      get currentUser() { return currentUser; },
      getIdToken: async () => {
        if (!currentUser) throw new Error("Sign in first.");
        return currentUser.getIdToken();
      },
      signInGoogle: () => signInWithRedirect(auth, provider),
      signInEmail: (email, password) => signInWithEmailAndPassword(auth, email, password),
      registerEmail: (email, password) => createUserWithEmailAndPassword(auth, email, password),
      resetPassword: (email) => sendPasswordResetEmail(auth, email),
      signOut: () => signOut(auth),
      onAuthStateChanged: (callback) => onAuthStateChanged(auth, callback)
    };

    await getRedirectResult(auth).catch((error) => {
      if (error.code !== "auth/no-auth-event") throw error;
    });

    onAuthStateChanged(auth, (user) => {
      currentUser = user;
      dispatchAuthReady();
    });
  } catch (error) {
    initError = error?.message || "Could not initialize sign-in.";
    window.SVAuth = makeAuthFacade();
    dispatchAuthReady();
  }
}

function makeAuthFacade() {
  return {
    get currentUser() { return currentUser; },
    get error() { return initError; },
    signInGoogle: async () => { throw new Error(initError || "Firebase is not configured."); },
    signInEmail: async () => { throw new Error(initError || "Firebase is not configured."); },
    registerEmail: async () => { throw new Error(initError || "Firebase is not configured."); },
    resetPassword: async () => { throw new Error(initError || "Firebase is not configured."); },
    signOut: async () => {},
    getIdToken: async () => ""
  };
}

function dispatchAuthReady() {
  window.dispatchEvent(new CustomEvent("studiovoice-auth-ready", {
    detail: { user: currentUser, error: initError }
  }));
}

initializeStudioVoiceAuth();
