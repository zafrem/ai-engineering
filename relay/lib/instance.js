import { makeRelay } from './relay.js';
import { upstashStore } from './store.js';

export const relay = makeRelay(upstashStore());
