// Compare local calendar dates so a title is available on its release day.
export function isUpcoming(date) {
  return Boolean(date && new Date(`${date}T00:00:00`).getTime() > Date.now());
}
