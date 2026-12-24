import pino from 'pino';

// Shared logger for the API routes. Set LOG_LEVEL (for example "debug") to change verbosity.
export const logger = pino({ level: process.env.LOG_LEVEL || 'info' });
