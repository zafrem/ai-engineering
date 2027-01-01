import { relay } from '../lib/instance.js';

export const GET = (request) => relay.devices(request);
export const PATCH = (request) => relay.devices(request);
export const DELETE = (request) => relay.devices(request);
