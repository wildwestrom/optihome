import { describe, expect, it } from 'vitest';
import type { Listing } from './budget';
import {
  DEFAULT_TRANSPORT_MODE,
  PRIORITIES,
  TRANSPORT_MODES,
  createCommuteConstraint,
  filterReachable,
  isReachable,
  type CommuteConstraint,
} from './commute';

const makeListing = (locationId: number): Listing => ({
  housingType: 'apartment',
  deal: 'jeonse',
  amountManwon: 40000,
  monthlyRentManwon: 0,
  floorSpace: 59,
  locationId,
});

describe('Commute domain constants & defaults', () => {
  it('exposes the exact Lean spec variants for TransportMode and Priority', () => {
    expect(TRANSPORT_MODES).toEqual(['publicTransit', 'driving', 'walking', 'cycling']);
    expect(PRIORITIES).toEqual(['required', 'preferred']);
    expect(DEFAULT_TRANSPORT_MODE).toBe('publicTransit');
  });

  it('defaults transportMode to publicTransit when creating a CommuteConstraint', () => {
    const constraint = createCommuteConstraint({
      label: 'Gangnam',
      maxTravelMinutes: 30,
      priority: 'required',
    });
    expect(constraint).toEqual({
      label: 'Gangnam',
      maxTravelMinutes: 30,
      priority: 'required',
      transportMode: 'publicTransit',
    });
  });
});

describe('isReachable', () => {
  const work: CommuteConstraint = {
    label: 'Work',
    maxTravelMinutes: 30,
    priority: 'required',
    transportMode: 'publicTransit',
  };
  const school: CommuteConstraint = {
    label: 'School',
    maxTravelMinutes: 25,
    priority: 'required',
    transportMode: 'walking',
  };
  const gym: CommuteConstraint = {
    label: 'Gym',
    maxTravelMinutes: 15,
    priority: 'preferred',
    transportMode: 'cycling',
  };

  it('returns true iff every required constraint is satisfied (isReachable_iff_allRequiredSatisfied)', () => {
    const satisfies = (locationId: number, c: CommuteConstraint): boolean => {
      if (c.label === 'Work') return locationId === 1 || locationId === 2;
      if (c.label === 'School') return locationId === 2 || locationId === 3;
      return false; // Gym is never satisfied
    };

    expect(isReachable(satisfies, [], 99)).toBe(true);
    expect(isReachable(satisfies, [gym], 99)).toBe(true);
    expect(isReachable(satisfies, [work, school, gym], 1)).toBe(false);
    expect(isReachable(satisfies, [work, school, gym], 2)).toBe(true);
    expect(isReachable(satisfies, [work, school, gym], 3)).toBe(false);
  });
});

describe('filterReachable', () => {
  const listings: Listing[] = [makeListing(1), makeListing(2), makeListing(3)];
  const work: CommuteConstraint = {
    label: 'Work',
    maxTravelMinutes: 30,
    priority: 'required',
    transportMode: 'publicTransit',
  };
  const school: CommuteConstraint = {
    label: 'School',
    maxTravelMinutes: 20,
    priority: 'required',
    transportMode: 'driving',
  };
  const park: CommuteConstraint = {
    label: 'Park',
    maxTravelMinutes: 10,
    priority: 'preferred',
    transportMode: 'walking',
  };

  it('never filters out listings for preferred constraints (filterReachable_preferredNeverFilters)', () => {
    const satisfies = (locationId: number, c: CommuteConstraint): boolean => {
      if (c.label === 'Work') return locationId === 1 || locationId === 2;
      // Preferred constraint fails for every location
      return false;
    };

    const withoutPreferred = filterReachable(satisfies, [work], listings);
    const withPreferred = filterReachable(satisfies, [park, work], listings);

    expect(withPreferred).toEqual(withoutPreferred);
    expect(withPreferred.map((l) => l.locationId)).toEqual([1, 2]);
  });

  it('returns an empty list when the required intersection is empty (filterReachable_emptyWhenRequiredIntersectionEmpty)', () => {
    const disjointSatisfies = (locationId: number, c: CommuteConstraint): boolean => {
      if (c.label === 'Work') return locationId === 1;
      if (c.label === 'School') return locationId === 2;
      return true;
    };

    expect(filterReachable(disjointSatisfies, [work, school, park], listings)).toEqual([]);
  });
});
