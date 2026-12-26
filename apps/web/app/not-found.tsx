import NotFoundInShell from './(app)/not-found';

export const metadata = { title: 'Not found · Fortitude' };

/**
 * An address outside every screen (`/nope`) lands here, not in the signed-in
 * frame, so it used to be a bare "404". It says the same words as the framed
 * page, with the same way home; signing in again is one tap from Home.
 */
export default function RootNotFound() {
  return (
    <main className="min-h-dvh px-4">
      <NotFoundInShell />
    </main>
  );
}
