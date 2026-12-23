import path from 'node:path';

/** Where the signed-in browser state is stored by auth.setup.ts (git-ignored). */
export const STATE = path.join(__dirname, '.auth', 'user.json');
