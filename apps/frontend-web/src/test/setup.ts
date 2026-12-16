import { afterAll, beforeEach } from 'vitest'
import { cleanup } from '@testing-library/react'

// Cleanup after each test
beforeEach(() => {
  cleanup()
})

// Global cleanup after all tests
afterAll(() => {
  cleanup()
})
