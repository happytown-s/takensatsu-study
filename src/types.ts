export interface Question {
  id: number
  category: string
  question: string
  options: {
    text: string
    correct: boolean
  }[]
  explanation: string
}

export interface CalcQuestion extends Question {
  cheatsheet: string
}
