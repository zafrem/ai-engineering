import { relay } from '../lib/instance.js';

export const GET = (request) => relay.getStatus(request);
export const PUT = (request) => relay.putStatus(request);
