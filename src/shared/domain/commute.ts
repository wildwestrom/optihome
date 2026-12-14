import type { Listing } from './budget';

/**
 * Travel mode used to compute a commute area from a destination.
 * Mirrors `Spec.Commute.TransportMode`.
 */
export const TRANSPORT_MODES = ['publicTransit', 'driving', 'walking', 'cycling'] as const;
export type TransportMode = (typeof TRANSPORT_MODES)[number];

export const DEFAULT_TRANSPORT_MODE: TransportMode = 'publicTransit';

/**
 * Whether a commute constraint filters listings out (`required`) or only
 * appears as a visual overlay (`preferred`).
 * Mirrors `Spec.Commute.Priority`.
 */
export const PRIORITIES = ['required', 'preferred'] as const;
export type Priority = (typeof PRIORITIES)[number];

/**
 * A commute requirement to a destination within a maximum travel time.
 * Mirrors `Spec.Commute.CommuteConstraint`.
 */
export interface CommuteConstraint {
  readonly label: string;
  readonly maxTravelMinutes: number;
  readonly priority: Priority;
  readonly transportMode: TransportMode;
}

export interface CommuteConstraintInput {
  readonly label: string;
  readonly maxTravelMinutes: number;
  readonly priority: Priority;
  readonly transportMode?: TransportMode;
}

export function createCommuteConstraint(
  input: CommuteConstraintInput,
): CommuteConstraint {
  return {
    label: input.label,
    maxTravelMinutes: input.maxTravelMinutes,
    priority: input.priority,
    transportMode: input.transportMode ?? DEFAULT_TRANSPORT_MODE,
  };
}

/**
 * Predicate checking whether a location satisfies a commute constraint
 * (abstracts geometric isochrone containment computed by the shell).
 */
export type CommuteSatisfactionPredicate = (
  locationId: number,
  constraint: CommuteConstraint,
) => boolean;

/**
 * Checks whether a location satisfies every required commute constraint.
 * Mirrors `Spec.Commute.isReachable`.
 */
export function isReachable(
  satisfies: CommuteSatisfactionPredicate,
  constraints: readonly CommuteConstraint[],
  locationId: number,
): boolean {
  return constraints
    .filter((c) => c.priority === 'required')
    .every((c) => satisfies(locationId, c));
}

/**
 * Keeps only listings whose location lies in the intersection of all required
 * commute constraints; preferred constraints never remove listings.
 * Mirrors `Spec.Commute.filterReachable`.
 */
export function filterReachable<T extends Pick<Listing, 'locationId'> = Listing>(
  satisfies: CommuteSatisfactionPredicate,
  constraints: readonly CommuteConstraint[],
  listings: readonly T[],
): T[] {
  return listings.filter((listing) =>
    isReachable(satisfies, constraints, listing.locationId),
  );
}
