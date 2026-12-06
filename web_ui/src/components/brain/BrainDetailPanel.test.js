import { relationLabel } from './BrainDetailPanel';

describe('relationLabel', () => {
  it('words the links between Sparky\'s own views', () => {
    expect(relationLabel('IN_TENSION_WITH')).toBe('In tension with');
    expect(relationLabel('REFINES')).toBe('Refines');
    expect(relationLabel('SUPPORTS')).toBe('Supports');
    expect(relationLabel('EXAMPLE_OF')).toBe('Example of');
  });

  it('keeps other relations as they are and falls back to Related', () => {
    expect(relationLabel('ABOUT')).toBe('ABOUT');
    expect(relationLabel('')).toBe('Related');
    expect(relationLabel(undefined)).toBe('Related');
  });
});
