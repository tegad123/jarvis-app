/** The lead form's closed answers. The API refuses anything else. */
export const PRE_APPROVED = [
  { value: 'yes', label: 'Pre-approved' },
  { value: 'no', label: 'Not pre-approved' },
]

export const RENT_OWN = [
  { value: 'rent', label: 'Rents' },
  { value: 'own', label: 'Owns' },
]

export function qualifierLine(l: {
  price_point?: string
  pre_approved?: string
  timeline?: string
  rent_own?: string
  lease_expiration?: string
}): string[] {
  const out: string[] = []
  if (l.price_point) out.push(`Budget ${l.price_point}`)
  if (l.pre_approved) out.push(l.pre_approved === 'yes' ? 'Pre-approved' : 'Not pre-approved')
  if (l.timeline) out.push(`Timeline ${l.timeline}`)
  if (l.rent_own === 'rent') out.push(l.lease_expiration ? `Rents, lease ends ${l.lease_expiration}` : 'Rents')
  if (l.rent_own === 'own') out.push('Owns')
  return out
}
